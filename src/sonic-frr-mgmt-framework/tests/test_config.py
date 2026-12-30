import copy
import re
from unittest.mock import MagicMock, NonCallableMagicMock, patch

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
        # cmd is now a list: ['vtysh', '-c', ..., '-c', last_cmd]
        # Extract last -c value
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

# EVPN MH global timer configuration (EVPN_MH_GLOBAL). This handler is key-map
# driven, so it follows the same add/delete pattern as the BGP globals tests.
evpn_mh_global_data = [
    CmdMapTestInfo('EVPN_MH_GLOBAL', 'default', {'startup_delay': '30'},
                  [conf_cmd, '{}evpn mh startup-delay 30']),
    CmdMapTestInfo('EVPN_MH_GLOBAL', 'default', {'mac_holdtime': '1080'},
                  [conf_cmd, '{}evpn mh mac-holdtime 1080']),
    CmdMapTestInfo('EVPN_MH_GLOBAL', 'default', {'neigh_holdtime': '1080'},
                  [conf_cmd, '{}evpn mh neigh-holdtime 1080']),
]

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def data_set_del_test(test_data, run_cmd, skip_del=False):
    from frrcfgd.frrcfgd import BGPConfigDaemon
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


def render_default_originate(table, vrf, peer, af, row):
    """default-originate lines that the startup template renders for one AF row (None: no row)."""
    import os
    from jinja2 import Environment, FileSystemLoader
    template_dir = os.path.join(os.path.dirname(__file__), '..', 'templates', 'bgpd')
    env = Environment(loader=FileSystemLoader(template_dir))
    tables = {} if row is None else {table: {(vrf, peer, af): row}}
    out = env.get_template('bgpd.conf.db.addr_family.j2').render(vrf=vrf, **tables)
    return [' '.join(line.split()) for line in out.splitlines() if 'default-originate' in line]


DO = 'neighbor {} default-originate'
DO_RM = 'neighbor {} default-originate route-map '
NO_DO = 'no neighbor {} default-originate'
NO_DO_RM = 'no neighbor {} default-originate route-map '


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('table, vrf, peer, af', [
    ('BGP_NEIGHBOR_AF', 'default', '10.0.0.1', 'ipv4_unicast'),
    ('BGP_NEIGHBOR_AF', 'Vrf_red', '2001:db8::1', 'ipv6_unicast'),
    ('BGP_PEER_GROUP_AF', 'default', 'PG_V4', 'ipv4_unicast'),
    ('BGP_PEER_GROUP_AF', 'Vrf_red', 'PG_V6', 'ipv6_unicast'),
])
@pytest.mark.parametrize('steps', [
    # default_rmap alone does not originate; send_default_route turns it on
    [({'default_rmap': 'RM_DEF'}, []),
     ({'default_rmap': 'RM_DEF', 'send_default_route': 'true'}, [DO_RM + 'RM_DEF']),
     ({'send_default_route': 'true'}, [DO]),
     (None, [NO_DO])],
    # send_default_route false wins over default_rmap
    [({'send_default_route': 'false', 'default_rmap': 'RM_DEF'}, [NO_DO_RM + 'RM_DEF']),
     ({'send_default_route': 'false', 'default_rmap': 'RM_NEW'}, [NO_DO_RM + 'RM_NEW']),
     ({'send_default_route': 'true', 'default_rmap': 'RM_NEW'}, [DO_RM + 'RM_NEW']),
     ({'send_default_route': 'false', 'default_rmap': 'RM_NEW'}, [NO_DO_RM + 'RM_NEW'])],
    # changing or removing the route map keeps default-originate on
    [({'send_default_route': 'true', 'default_rmap': 'RM_DEF'}, [DO_RM + 'RM_DEF']),
     ({'send_default_route': 'true', 'default_rmap': 'RM_NEW'}, [DO_RM + 'RM_NEW']),
     ({'send_default_route': 'true'}, [DO]),
     ({'send_default_route': 'true', 'default_rmap': 'RM_DEF'}, [DO_RM + 'RM_DEF']),
     (None, [NO_DO_RM + 'RM_DEF'])],
    # a default_rmap left without send_default_route stays inert and is not reused later
    [({'send_default_route': 'true', 'default_rmap': 'RM_DEF'}, [DO_RM + 'RM_DEF']),
     ({'default_rmap': 'RM_DEF'}, [NO_DO_RM + 'RM_DEF']),
     ({'default_rmap': 'RM_NEW'}, []),
     (None, []),
     ({'send_default_route': 'true'}, [DO])],
    # a send_default_route value that is not a boolean enables nothing
    [({'send_default_route': 'yes', 'default_rmap': 'RM_DEF'}, [])],
])
def test_bgp_nbr_af_default_originate(run_cmd, table, vrf, peer, af, steps):
    """Runtime default-originate matches the startup template after every row update."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = dict(daemon.table_handler_list)
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', vrf, {'local_asn': '100'})
    key = '|'.join([vrf, peer, af])
    context = ['router bgp 100 vrf ' + vrf, 'address-family {} unicast'.format(af.split('_')[0])]
    frr_line = None
    sent = []
    for row, _ in steps:
        run_cmd.reset_mock()
        hdlr[table](table, key, copy.deepcopy(row))
        calls = [c[0][1] for c in run_cmd.call_args_list if 'default-originate' in c[0][1][-1]]
        assert all(arg in call for call in calls for arg in context), calls
        cmds = [' '.join(call[-1].split()) for call in calls]
        sent.append(cmds)
        # bgpd: the set form replaces the route map (none clears it), any 'no' form removes both
        for cmd in cmds:
            frr_line = None if cmd.startswith('no ') else cmd
        assert render_default_originate(table, vrf, peer, af, row) == ([frr_line] if frr_line else []), (row, cmds)
    assert sent == [[cmd.format(peer) for cmd in expected] for _, expected in steps]


def test_evpn_mh_global():
    data_set_del_test(evpn_mh_global_data)

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_ethernet_segment(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT']
    assert(len(hdlr) == 1)
    hdlr = hdlr[0]

    # Each config clears the previous es-* settings, then re-applies the ConfigDB row.
    def es_clear(ifname):
        return ['vtysh', '-c', 'configure terminal', '-c', 'interface {}'.format(ifname),
                '-c', 'no evpn mh es-sys-mac',
                '-c', 'no evpn mh es-df-pref',
                '-c', 'no evpn mh es-id']

    def set_entries(es_entry, pc_entry=None):
        def _get_entry(table, key):
            if table == 'EVPN_ETHERNET_SEGMENT':
                return es_entry
            if table == 'PORTCHANNEL':
                return pc_entry if pc_entry is not None else {}
            return {}
        daemon.config_db.get_entry = MagicMock(side_effect=_get_entry)

    # Type-0: full ESI via es-id; default df_pref (32767) not programmed.
    set_entries({'type': 'TYPE_0_OPERATOR_CONFIGURED',
                 'esi': '00:01:02:03:04:05:06:07:08:AA',
                 'df_pref': '32767'})
    run_cmd.reset_mock()
    hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet10',
         {'type': 'TYPE_0_OPERATOR_CONFIGURED',
          'esi': '00:01:02:03:04:05:06:07:08:AA',
          'df_pref': '32767'})
    expected = es_clear('Ethernet10') + ['-c', 'evpn mh es-id 00:01:02:03:04:05:06:07:08:AA']
    run_cmd.assert_called_with('EVPN_ETHERNET_SEGMENT', expected, True, None)

    # Type-3 with explicit es_id; es-sys-mac from PORTCHANNEL; non-default df_pref.
    set_entries({'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10', 'df_pref': '12345'},
                pc_entry={'system_mac': '00:11:22:33:44:55'})
    run_cmd.reset_mock()
    hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0002',
         {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10', 'df_pref': '12345'})
    expected = (es_clear('PortChannel0002')
                + ['-c', 'evpn mh es-id 10']
                + ['-c', 'evpn mh es-sys-mac 00:11:22:33:44:55']
                + ['-c', 'evpn mh es-df-pref 12345'])
    run_cmd.assert_called_with('EVPN_ETHERNET_SEGMENT', expected, True, None)

    # Type-3 with explicit es_id + explicit es_sys_mac in the row (no PORTCHANNEL needed).
    set_entries({'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '7',
                 'es_sys_mac': '00:aa:bb:cc:dd:ee'})
    run_cmd.reset_mock()
    hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet20',
         {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '7',
          'es_sys_mac': '00:aa:bb:cc:dd:ee'})
    expected = (es_clear('Ethernet20')
                + ['-c', 'evpn mh es-id 7']
                + ['-c', 'evpn mh es-sys-mac 00:aa:bb:cc:dd:ee'])
    run_cmd.assert_called_with('EVPN_ETHERNET_SEGMENT', expected, True, None)

    # Type-3 without es_id: es-id derived from the PortChannel number; mac from PORTCHANNEL.
    set_entries({'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'df_pref': '50000'},
                pc_entry={'system_mac': '44:38:39:ff:ff:01'})
    run_cmd.reset_mock()
    hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0001',
         {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'df_pref': '50000'})
    expected = (es_clear('PortChannel0001')
                + ['-c', 'evpn mh es-id 1']
                + ['-c', 'evpn mh es-sys-mac 44:38:39:ff:ff:01']
                + ['-c', 'evpn mh es-df-pref 50000'])
    run_cmd.assert_called_with('EVPN_ETHERNET_SEGMENT', expected, True, None)

    # Type-3 with es_id but no PORTCHANNEL system_mac: FRR needs both, only clears + warning.
    set_entries({'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '5', 'df_pref': '50000'})
    run_cmd.reset_mock()
    with patch('frrcfgd.frrcfgd.syslog') as mock_syslog:
        mock_syslog.LOG_WARNING = 4
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet40',
             {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '5', 'df_pref': '50000'})
        warned = any(call.args and call.args[0] == mock_syslog.LOG_WARNING
                     and 'es-sys-mac' in call.args[1]
                     for call in mock_syslog.syslog.call_args_list)
        assert warned, 'expected a warning when es-sys-mac is missing for Type-3 ES'
    expected = es_clear('Ethernet40')
    run_cmd.assert_called_with('EVPN_ETHERNET_SEGMENT', expected, True, None)

    # df_pref-only update on a valid Type-3 ES: no teardown, only es-df-pref re-applied.
    set_entries({'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10', 'df_pref': '12345'},
                pc_entry={'system_mac': '00:11:22:33:44:55'})
    hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0009',
         {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10', 'df_pref': '12345'})
    set_entries({'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10', 'df_pref': '20000'},
                pc_entry={'system_mac': '00:11:22:33:44:55'})
    run_cmd.reset_mock()
    hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0009',
         {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10', 'df_pref': '20000'})
    expected = ['vtysh', '-c', 'configure terminal', '-c', 'interface PortChannel0009',
                '-c', 'evpn mh es-df-pref 20000']
    run_cmd.assert_called_with('EVPN_ETHERNET_SEGMENT', expected, True, None)

    # Delete: only clears are issued and ConfigDB is not queried.
    run_cmd.reset_mock()
    hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0009', None)
    expected = es_clear('PortChannel0009')
    run_cmd.assert_called_with('EVPN_ETHERNET_SEGMENT', expected, True, None)


def test_evpn_mh_template():
    """Render frr.conf.evpn_mh.j2 and confirm it matches the frrcfgd handler:
    Type-3 es-id is explicit es_id or derived from the interface number, es-sys-mac
    comes from PORTCHANNEL.system_mac, and default df_pref is omitted."""
    import os
    from jinja2 import Environment, FileSystemLoader
    tmpl_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'templates', 'frr')
    env = Environment(loader=FileSystemLoader(tmpl_dir), trim_blocks=True, lstrip_blocks=True)
    tmpl = env.get_template('frr.conf.evpn_mh.j2')

    ctx = {
        'EVPN_MH_GLOBAL': {'default': {'startup_delay': '30',
                                       'mac_holdtime': '1080',
                                       'neigh_holdtime': '1080'},
                           'bogus': {'startup_delay': '99'}},
        'EVPN_ETHERNET_SEGMENT': {
            'Ethernet10': {'type': 'TYPE_0_OPERATOR_CONFIGURED',
                           'esi': '00:01:02:03:04:05:06:07:08:AA', 'df_pref': '32767'},
            'PortChannel0002': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10',
                                'df_pref': '12345'},
            'PortChannel0001': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO',
                                'df_pref': '50000'},  # es_id derived from PortChannel number
            'Ethernet25': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '7',
                           'es_sys_mac': '00:aa:bb:cc:dd:ee'},  # explicit es_sys_mac, no PORTCHANNEL
            'Ethernet30': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO',
                           'es_id': '30'},  # es_id but no system_mac -> skipped
            'Ethernet0': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO'},  # derived es-id 0 + no mac -> skipped
        },
        'PORTCHANNEL': {'PortChannel0001': {'system_mac': '44:38:39:ff:ff:01'},
                        'PortChannel0002': {'system_mac': '00:11:22:33:44:55'}},
    }
    out = tmpl.render(**ctx)
    lines = [l.strip() for l in out.splitlines() if l.strip()]

    # Global MH timers: only the 'default' row is rendered (singleton).
    assert 'evpn mh startup-delay 30' in lines
    assert 'evpn mh mac-holdtime 1080' in lines
    assert 'evpn mh neigh-holdtime 1080' in lines
    assert 'evpn mh startup-delay 99' not in out

    # Type-0: full ESI via es-id; default df_pref (32767) is omitted.
    assert 'interface Ethernet10' in out
    assert 'evpn mh es-id 00:01:02:03:04:05:06:07:08:AA' in lines
    assert 'evpn mh es-df-pref 32767' not in out

    # Type-3 explicit es_id + es-sys-mac from PORTCHANNEL + non-default df_pref.
    assert 'interface PortChannel0002' in out
    assert 'evpn mh es-id 10' in lines
    assert 'evpn mh es-sys-mac 00:11:22:33:44:55' in lines
    assert 'evpn mh es-df-pref 12345' in lines

    # Type-3 with derived es-id (from PortChannel number) + es-sys-mac from PORTCHANNEL.
    assert 'interface PortChannel0001' in out
    assert 'evpn mh es-id 1' in lines
    assert 'evpn mh es-sys-mac 44:38:39:ff:ff:01' in lines
    assert 'evpn mh es-df-pref 50000' in lines

    # Type-3 with explicit es_sys_mac in the row (no PORTCHANNEL needed).
    assert 'interface Ethernet25' in out
    assert 'evpn mh es-id 7' in lines
    assert 'evpn mh es-sys-mac 00:aa:bb:cc:dd:ee' in lines

    # Type-3 with es_id but no PORTCHANNEL system_mac: FRR needs both, so nothing is emitted.
    assert 'interface Ethernet30' not in out

    # Type-3 with no es_id and a derived es-id of 0 (Ethernet0) + no mac: nothing emitted.
    assert 'interface Ethernet0' not in out


def _es_cmd(ifname, *lines):
    cmd = ['vtysh', '-c', 'configure terminal', '-c', 'interface {}'.format(ifname)]
    for line in lines:
        cmd += ['-c', line]
    return cmd

_ES_CLEAR = ('no evpn mh es-sys-mac', 'no evpn mh es-df-pref', 'no evpn mh es-id')


def _es_calls(run_cmd):
    return [c.args[1] for c in run_cmd.call_args_list if c.args[0] == 'EVPN_ETHERNET_SEGMENT']


def _es_db(config_db_cls, es_rows, pc_rows=None, metadata=None):
    """Point the daemon's CONFIG_DB reads at in-memory EVPN_ETHERNET_SEGMENT/PORTCHANNEL rows."""
    tables = {'EVPN_ETHERNET_SEGMENT': es_rows, 'PORTCHANNEL': pc_rows if pc_rows is not None else {}}
    def get_entry(table, key):
        if table == 'DEVICE_METADATA':
            return dict(metadata or {})
        return dict(tables.get(table, {}).get(key, {}))
    def get_table(table):
        return {k: dict(v) for k, v in tables.get(table, {}).items()}
    return [patch.object(config_db_cls, 'get_entry', MagicMock(side_effect=get_entry), create=True),
            patch.object(config_db_cls, 'get_table', MagicMock(side_effect=get_table), create=True),
            patch.object(config_db_cls, 'get_table_data', MagicMock(return_value={})),
            patch.object(config_db_cls, 'serialize_key', MagicMock(side_effect=lambda k: k), create=True)]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_ethernet_segment_replay_no_teardown(run_cmd):
    """A CONFIG_DB replay re-adds each valid ES without the clears that would flap a live ES."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    run_cmd.return_value = True
    es_rows = {
        'PortChannel0002': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10', 'df_pref': '12345'},
        'Ethernet10': {'type': 'TYPE_0_OPERATOR_CONFIGURED', 'esi': '00:01:02:03:04:05:06:07:08:AA'},
        'Ethernet40': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '5'},  # no system MAC
    }
    pc_rows = {'PortChannel0002': {'system_mac': '00:11:22:33:44:55'}}
    patches = _es_db(ExtConfigDBConnector, es_rows, pc_rows,
                     {'docker_routing_config_mode': 'unified', 'use_template_render_for_restore': 'false'})
    for p in patches:
        p.start()
    try:
        daemon = BGPConfigDaemon()
    finally:
        for p in patches:
            p.stop()
    assert daemon._replaying is False
    assert sorted(_es_calls(run_cmd)) == sorted([
        _es_cmd('PortChannel0002', 'evpn mh es-id 10', 'evpn mh es-sys-mac 00:11:22:33:44:55',
                'evpn mh es-df-pref 12345'),
        _es_cmd('Ethernet10', 'evpn mh es-id 00:01:02:03:04:05:06:07:08:AA', 'no evpn mh es-df-pref'),
        # Nothing to re-add: the replay still clears whatever FRR holds for the interface.
        _es_cmd('Ethernet40', *_ES_CLEAR),
    ])

    # A live identity change after the replay still tears the old ES down first.
    run_cmd.reset_mock()
    hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT'][0]
    new_row = {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '11', 'df_pref': '12345'}
    es_rows['PortChannel0002'] = new_row
    patches = _es_db(ExtConfigDBConnector, es_rows, pc_rows)
    for p in patches:
        p.start()
    try:
        daemon.table_data_cache['EVPN_ETHERNET_SEGMENT&&PortChannel0002'] = {
            'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '10', 'df_pref': '12345'}
        hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0002', dict(new_row))
    finally:
        for p in patches:
            p.stop()
    run_cmd.assert_called_with('EVPN_ETHERNET_SEGMENT',
                               _es_cmd('PortChannel0002', *_ES_CLEAR, 'evpn mh es-id 11',
                                       'evpn mh es-sys-mac 00:11:22:33:44:55',
                                       'evpn mh es-df-pref 12345'),
                               True, None)


class _FakeZebraEsi:
    """Stands in for zebra's ESI checks: an es-id another interface holds is refused."""
    def __init__(self):
        self.owner = {}   # es-id -> interface
    def __call__(self, table, cmd, *args):
        if table != 'EVPN_ETHERNET_SEGMENT':
            return True
        ifname = cmd[4].split()[1]
        ok = True
        for line in cmd[6::2]:
            if line == 'no evpn mh es-id':
                self.owner = {e: i for e, i in self.owner.items() if i != ifname}
            elif line.startswith('evpn mh es-id '):
                es_id = line.split()[-1]
                if self.owner.get(es_id, ifname) != ifname:
                    ok = False
                    continue
                self.owner = {e: i for e, i in self.owner.items() if i != ifname}
                self.owner[es_id] = ifname
        return ok


_ESI_A = '00:01:02:03:04:05:06:07:08:AA'
_ESI_B = '00:01:02:03:04:05:06:07:08:BB'


def _type0(esi, **extra):
    return dict({'type': 'TYPE_0_OPERATOR_CONFIGURED', 'esi': esi}, **extra)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_ethernet_segment_refused_esi_retried(run_cmd):
    """An ESI moving between interfaces: B's add is refused while A still holds the ESI,
    and is retried once A's ES is removed."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    zebra = run_cmd.side_effect = _FakeZebraEsi()
    es_rows = {'Ethernet1': _type0(_ESI_A)}
    patches = _es_db(ExtConfigDBConnector, es_rows)
    for p in patches:
        p.start()
    try:
        daemon = BGPConfigDaemon()
        hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT'][0]
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet1', _type0(_ESI_A))
        assert zebra.owner == {_ESI_A: 'Ethernet1'}

        # B's SET is handled before A's DEL: refused, nothing cached, kept pending.
        es_rows['Ethernet2'] = _type0(_ESI_A)
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet2', _type0(_ESI_A))
        assert zebra.owner == {_ESI_A: 'Ethernet1'}
        assert daemon.evpn_es_pending == {'Ethernet2'}
        assert 'EVPN_ETHERNET_SEGMENT&&Ethernet2' not in daemon.table_data_cache

        # A's DEL frees the ESI, and B is re-applied in the same update.
        run_cmd.reset_mock()
        del es_rows['Ethernet1']
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet1', None)
    finally:
        for p in patches:
            p.stop()
    assert _es_calls(run_cmd) == [
        _es_cmd('Ethernet1', *_ES_CLEAR),
        _es_cmd('Ethernet2', *_ES_CLEAR, 'evpn mh es-id {}'.format(_ESI_A)),
    ]
    assert zebra.owner == {_ESI_A: 'Ethernet2'}
    assert daemon.evpn_es_pending == set()
    assert daemon.table_data_cache['EVPN_ETHERNET_SEGMENT&&Ethernet2'] == _type0(_ESI_A)
    assert 'EVPN_ETHERNET_SEGMENT&&Ethernet1' not in daemon.table_data_cache


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_ethernet_segment_refused_change_then_revert(run_cmd):
    """A refused identity change clears the interface's ES, so reverting the row re-creates it."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    zebra = run_cmd.side_effect = _FakeZebraEsi()
    es_rows = {'Ethernet1': _type0(_ESI_B), 'Ethernet2': _type0(_ESI_A)}
    patches = _es_db(ExtConfigDBConnector, es_rows)
    for p in patches:
        p.start()
    try:
        daemon = BGPConfigDaemon()
        hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT'][0]
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet1', _type0(_ESI_B))
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet2', _type0(_ESI_A))
        es_rows['Ethernet2'] = _type0(_ESI_B)
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet2', _type0(_ESI_B))
        assert zebra.owner == {_ESI_B: 'Ethernet1'}
        assert daemon.evpn_es_pending == {'Ethernet2'}

        run_cmd.reset_mock()
        es_rows['Ethernet2'] = _type0(_ESI_A)
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet2', _type0(_ESI_A))
    finally:
        for p in patches:
            p.stop()
    assert _es_calls(run_cmd) == [_es_cmd('Ethernet2', *_ES_CLEAR, 'evpn mh es-id {}'.format(_ESI_A))]
    assert zebra.owner == {_ESI_B: 'Ethernet1', _ESI_A: 'Ethernet2'}
    assert daemon.evpn_es_pending == set()


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_ethernet_segment_refused_esi_stays_pending(run_cmd):
    """A new ES or a df_pref-only change frees no ESI and does not retry a pending row."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    zebra = run_cmd.side_effect = _FakeZebraEsi()
    es_rows = {'Ethernet1': _type0(_ESI_A), 'Ethernet2': _type0(_ESI_A),
               'Ethernet3': _type0(_ESI_B, df_pref='100')}
    patches = _es_db(ExtConfigDBConnector, es_rows)
    for p in patches:
        p.start()
    try:
        daemon = BGPConfigDaemon()
        hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT'][0]
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet1', _type0(_ESI_A))
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet2', _type0(_ESI_A))
        assert daemon.evpn_es_pending == {'Ethernet2'}
        run_cmd.reset_mock()
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet3', _type0(_ESI_B, df_pref='100'))
        es_rows['Ethernet3']['df_pref'] = '200'
        hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet3', _type0(_ESI_B, df_pref='200'))
    finally:
        for p in patches:
            p.stop()
    assert _es_calls(run_cmd) == [
        _es_cmd('Ethernet3', *_ES_CLEAR, 'evpn mh es-id {}'.format(_ESI_B), 'evpn mh es-df-pref 100'),
        _es_cmd('Ethernet3', 'evpn mh es-df-pref 200'),
    ]
    assert daemon.evpn_es_pending == {'Ethernet2'}
    assert zebra.owner == {_ESI_A: 'Ethernet1', _ESI_B: 'Ethernet3'}


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_ethernet_segment_portchannel_system_mac(run_cmd):
    """A Type-3 ES without es_sys_mac follows its PORTCHANNEL.system_mac as it is set or changed."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    run_cmd.return_value = True
    es_rows = {'PortChannel0001': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO'},
               'PortChannel0002': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'es_id': '2',
                                   'es_sys_mac': '00:aa:bb:cc:dd:ee'}}
    pc_rows = {'PortChannel0001': {'admin_status': 'up'},
               'PortChannel0002': {'admin_status': 'up', 'system_mac': '00:11:22:33:44:55'}}
    patches = _es_db(ExtConfigDBConnector, es_rows, pc_rows)
    for p in patches:
        p.start()
    try:
        daemon = BGPConfigDaemon()
        daemon.subscribe_all()
        daemon.config_db.subscribe.assert_any_call('PORTCHANNEL', daemon.portchannel_handler)
        hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT'][0]
        es_key = 'EVPN_ETHERNET_SEGMENT&&PortChannel0001'
        def pc_event(ifname, row):
            run_cmd.reset_mock()
            daemon.portchannel_handler('PORTCHANNEL', ifname, row)
            return _es_calls(run_cmd)

        # No system_mac yet: only the clears, nothing cached.
        run_cmd.reset_mock()
        hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0001', dict(es_rows['PortChannel0001']))
        assert _es_calls(run_cmd) == [_es_cmd('PortChannel0001', *_ES_CLEAR)]
        assert es_key not in daemon.table_data_cache
        hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0002', dict(es_rows['PortChannel0002']))

        # system_mac arrives later: the ES is created.
        pc_rows['PortChannel0001']['system_mac'] = '44:38:39:ff:ff:01'
        assert pc_event('PortChannel0001', dict(pc_rows['PortChannel0001'])) == [
            _es_cmd('PortChannel0001', *_ES_CLEAR, 'evpn mh es-id 1', 'evpn mh es-sys-mac 44:38:39:ff:ff:01')]
        assert daemon.table_data_cache[es_key] == es_rows['PortChannel0001']

        # Another PORTCHANNEL field changes, or the MAC is rewritten in another case: nothing to do.
        pc_rows['PortChannel0001']['admin_status'] = 'down'
        assert pc_event('PortChannel0001', dict(pc_rows['PortChannel0001'])) == []
        assert pc_event('PortChannel0001', {'admin_status': 'down', 'system_mac': '44:38:39:FF:FF:01'}) == []

        # system_mac changes: the ES is re-created with the new ESI.
        pc_rows['PortChannel0001']['system_mac'] = '44:38:39:ff:ff:02'
        assert pc_event('PortChannel0001', dict(pc_rows['PortChannel0001'])) == [
            _es_cmd('PortChannel0001', *_ES_CLEAR, 'evpn mh es-id 1', 'evpn mh es-sys-mac 44:38:39:ff:ff:02')]

        # PortChannel removed: the ES loses its system MAC and is cleared.
        del pc_rows['PortChannel0001']
        assert pc_event('PortChannel0001', None) == [_es_cmd('PortChannel0001', *_ES_CLEAR)]

        # An explicit es_sys_mac wins, so its PortChannel's system_mac is not followed.
        assert pc_event('PortChannel0002', {'admin_status': 'up', 'system_mac': '00:11:22:33:44:66'}) == []

        # Once the ES row is deleted, the PortChannel is no longer followed.
        hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0001', None)
        del es_rows['PortChannel0001']
        assert pc_event('PortChannel0001', {'system_mac': '44:38:39:ff:ff:03'}) == []
        assert daemon.evpn_es_pc_mac == {}
    finally:
        for p in patches:
            p.stop()


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_ethernet_segment_portchannel_mac_seen_by_df_pref_update(run_cmd):
    """A df_pref-only update that reads a new system_mac does not apply it, so the
    PORTCHANNEL event that follows still re-creates the ES."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    run_cmd.return_value = True
    es_rows = {'PortChannel0001': {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'df_pref': '100'}}
    pc_rows = {'PortChannel0001': {'system_mac': '44:38:39:ff:ff:01'}}
    patches = _es_db(ExtConfigDBConnector, es_rows, pc_rows)
    for p in patches:
        p.start()
    try:
        daemon = BGPConfigDaemon()
        hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT'][0]
        hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0001', dict(es_rows['PortChannel0001']))
        es_rows['PortChannel0001']['df_pref'] = '200'
        pc_rows['PortChannel0001']['system_mac'] = '44:38:39:ff:ff:02'
        run_cmd.reset_mock()
        hdlr('EVPN_ETHERNET_SEGMENT', 'PortChannel0001', dict(es_rows['PortChannel0001']))
        assert _es_calls(run_cmd) == [_es_cmd('PortChannel0001', 'evpn mh es-df-pref 200')]
        run_cmd.reset_mock()
        daemon.portchannel_handler('PORTCHANNEL', 'PortChannel0001', dict(pc_rows['PortChannel0001']))
    finally:
        for p in patches:
            p.stop()
    assert _es_calls(run_cmd) == [
        _es_cmd('PortChannel0001', *_ES_CLEAR, 'evpn mh es-id 1', 'evpn mh es-sys-mac 44:38:39:ff:ff:02',
                'evpn mh es-df-pref 200')]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_ethernet_segment_portchannel_system_mac_after_start(run_cmd):
    """Without a replay (FRR config rendered from the template), a system_mac change after
    the daemon starts still re-creates the ES."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    run_cmd.return_value = True
    es_row = {'type': 'TYPE_3_MAC_BASED', 'esi': 'AUTO', 'df_pref': '50000'}
    es_rows = {'PortChannel0001': dict(es_row)}
    pc_rows = {'PortChannel0001': {'system_mac': '44:38:39:FF:FF:01'}}
    patches = _es_db(ExtConfigDBConnector, es_rows, pc_rows)
    patches[2] = patch.object(ExtConfigDBConnector, 'get_table_data', MagicMock(
        return_value={'EVPN_ETHERNET_SEGMENT&&PortChannel0001': dict(es_row)}))
    for p in patches:
        p.start()
    try:
        daemon = BGPConfigDaemon()
        assert _es_calls(run_cmd) == []
        assert daemon.evpn_es_pc_mac == {'PortChannel0001': '44:38:39:ff:ff:01'}
        daemon.portchannel_handler('PORTCHANNEL', 'PortChannel0001', dict(pc_rows['PortChannel0001']))
        assert _es_calls(run_cmd) == []
        pc_rows['PortChannel0001']['system_mac'] = '44:38:39:ff:ff:02'
        daemon.portchannel_handler('PORTCHANNEL', 'PortChannel0001', dict(pc_rows['PortChannel0001']))
    finally:
        for p in patches:
            p.stop()
    assert _es_calls(run_cmd) == [
        _es_cmd('PortChannel0001', *_ES_CLEAR, 'evpn mh es-id 1', 'evpn mh es-sys-mac 44:38:39:ff:ff:02',
                'evpn mh es-df-pref 50000')]
    assert daemon.table_data_cache['EVPN_ETHERNET_SEGMENT&&PortChannel0001'] == es_row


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

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_neighbor_before_peer_group_without_remote_as(run_cmd):
    """A neighbor with its own asn, processed before a group that has neither
    asn nor peer_type, is bound when the group is created."""

    harness = PeerGroupHarness(run_cmd)
    bind_cmd = 'neighbor 10.0.0.1 peer-group PG'
    harness.load([
        ('BGP_NEIGHBOR', 'default|10.0.0.1', {'asn': '65001', 'peer_group_name': 'PG'}),
        ('BGP_PEER_GROUP', 'default|PG', {'admin_status': 'up'}),
    ])
    assert harness.failed == [bind_cmd]
    assert bind_cmd in harness.sent[harness.sent.index('neighbor PG peer-group'):]

class PeerGroupMembershipHarness(PeerGroupHarness):
    """PeerGroupHarness with a fake bgpd that tracks every peer-group and its
    members. Like bgpd it refuses a bind to a missing group, and `no neighbor
    <group>` deletes the group's members with it. It also records the
    address-family of every AF command."""

    def __init__(self, run_cmd):
        self.groups = set()
        self.member = {}  # neighbor -> peer-group
        self.af_sent = []  # (index in sent, address-family line, command)
        super().__init__(run_cmd)

    def run_command(self, _table, command, *_args):
        cmd = command[-1]
        success = True
        if m := re.fullmatch(r'neighbor (\S+) peer-group', cmd):
            self.groups.add(m[1])
        elif m := re.fullmatch(r'no neighbor (\S+)', cmd):
            self.groups.discard(m[1])
            self.member = {n: g for n, g in self.member.items() if m[1] not in (n, g)}
        elif m := re.fullmatch(r'neighbor (\S+) peer-group (\S+)', cmd):
            success = m[2] in self.groups
            if success:
                self.member[m[1]] = m[2]
        if len(command) >= 3 and command[-3].startswith('address-family'):
            self.af_sent.append((len(self.sent), command[-3], cmd))
        self.sent.append(cmd)
        if not success:
            self.failed.append(cmd)
        return success

class PeerGroupBfdRejectedHarness(PeerGroupMembershipHarness):
    def run_command(self, table, command, *args):
        if command[-1] == 'neighbor PG bfd':
            self.sent.append(command[-1])
            self.failed.append(command[-1])
            return False
        return super().run_command(table, command, *args)

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_neighbor_bound_when_new_peer_group_attr_rejected(run_cmd):
    """The group is created in bgpd even if all of its own attributes are
    rejected; members processed before it must still be bound then, because a
    later write to the group no longer sees it as new."""

    harness = PeerGroupBfdRejectedHarness(run_cmd)
    harness.load([
        ('BGP_NEIGHBOR', 'default|10.0.0.1', {'asn': '65001', 'peer_group_name': 'PG'}),
        ('BGP_PEER_GROUP', 'default|PG', {'bfd': 'true'}),
    ])
    assert harness.member == {'10.0.0.1': 'PG'}

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_neighbor_af_reapplied_when_peer_group_created(run_cmd):
    """Every BGP_NEIGHBOR_AF row of a member, EVPN included, is re-sent once
    the member is bound to its new group."""

    harness = PeerGroupMembershipHarness(run_cmd)
    harness.load([
        ('BGP_NEIGHBOR', 'default|10.0.0.1', {'peer_group_name': 'PG'}),
        ('BGP_NEIGHBOR_AF', 'default|10.0.0.1|ipv4_unicast', {'admin_status': 'true'}),
        ('BGP_NEIGHBOR_AF', 'default|10.0.0.1|l2vpn_evpn', {'admin_status': 'true'}),
        ('BGP_PEER_GROUP', 'default|PG', {'peer_type': 'external'}),
    ])
    assert harness.member == {'10.0.0.1': 'PG'}
    bound_at = harness.sent.index('neighbor 10.0.0.1 peer-group PG', harness.sent.index('neighbor PG peer-group'))
    after_bind = [(af, cmd) for idx, af, cmd in harness.af_sent if idx > bound_at]
    assert ('address-family ipv4 unicast', 'neighbor 10.0.0.1 activate') in after_bind
    assert ('address-family l2vpn evpn', 'neighbor 10.0.0.1 activate') in after_bind


# ---------------------------------------------------------------------------
# Feature / regression tests for the frrcfgd BGP parity gaps (sonic-buildimage#28482):
#   * 'no bgp ebgp-requires-policy' emitted per BGP instance
#   * route-map 'on-match next' / 'on-match goto' (continue-flow) clause
#   * listen-range peer-group attribute drop on delete + re-create
# ---------------------------------------------------------------------------

def _collect_vtysh_lines(run_cmd):
    """Return every vtysh '-c' payload across all g_run_command calls, in order."""
    lines = []
    for call in run_cmd.call_args_list:
        argv = call[0][1]
        if not isinstance(argv, list):
            continue
        i = 0
        while i < len(argv):
            if argv[i] == '-c' and i + 1 < len(argv):
                lines.append(argv[i + 1])
                i += 2
            else:
                i += 1
    return lines


def _make_daemon():
    from frrcfgd.frrcfgd import BGPConfigDaemon
    return BGPConfigDaemon()


def _handler(daemon, table):
    hdlrs = [h for t, h in daemon.table_handler_list if t == table]
    assert len(hdlrs) == 1, "expected exactly one handler for {}".format(table)
    return hdlrs[0]


def _seed_bgp_asn(daemon, asn='100', vrf='default'):
    _handler(daemon, 'BGP_GLOBALS')('BGP_GLOBALS', vrf, {'local_asn': asn})


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_ebgp_requires_policy(run_cmd):
    """ebgp_requires_policy is field-driven (NOT an unconditional default): false ->
    'no bgp ebgp-requires-policy', true -> 'bgp ebgp-requires-policy'. The migrator sets it
    to replicate bgpcfgd's traditional behavior. See sonic-buildimage#28482."""
    daemon = _make_daemon()
    _seed_bgp_asn(daemon, '100')
    # Not set by default -> frrcfgd must not touch ebgp-requires-policy.
    assert not any('ebgp-requires-policy' in line for line in _collect_vtysh_lines(run_cmd)), \
        'ebgp-requires-policy must not be emitted unless the field is set'
    # Field false -> 'no bgp ebgp-requires-policy'
    run_cmd.reset_mock()
    _handler(daemon, 'BGP_GLOBALS')('BGP_GLOBALS', 'default',
                                    {'local_asn': '100', 'ebgp_requires_policy': 'false'})
    assert 'no bgp ebgp-requires-policy' in _collect_vtysh_lines(run_cmd), _collect_vtysh_lines(run_cmd)
    # Field true -> 'bgp ebgp-requires-policy'
    run_cmd.reset_mock()
    _handler(daemon, 'BGP_GLOBALS')('BGP_GLOBALS', 'default',
                                    {'local_asn': '100', 'ebgp_requires_policy': 'true'})
    assert 'bgp ebgp-requires-policy' in _collect_vtysh_lines(run_cmd), _collect_vtysh_lines(run_cmd)
    # Field false, then removed -> back to the YANG/FRR default (true), as after a restart
    _handler(daemon, 'BGP_GLOBALS')('BGP_GLOBALS', 'default',
                                    {'local_asn': '100', 'ebgp_requires_policy': 'false'})
    run_cmd.reset_mock()
    _handler(daemon, 'BGP_GLOBALS')('BGP_GLOBALS', 'default', {'local_asn': '100'})
    lines = _collect_vtysh_lines(run_cmd)
    assert 'bgp ebgp-requires-policy' in lines, lines
    assert 'no bgp ebgp-requires-policy' not in lines, lines


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_route_map_on_match(run_cmd):
    daemon = _make_daemon()
    rm_hdlr = _handler(daemon, 'ROUTE_MAP')
    # ON_MATCH_NEXT -> 'on-match next'
    rm_hdlr('ROUTE_MAP', 'RM_OMN|10',
            {'route_operation': 'permit', 'set_on_match_action': 'ON_MATCH_NEXT'})
    lines = _collect_vtysh_lines(run_cmd)
    assert 'route-map RM_OMN permit 10' in lines, lines
    assert any(line.strip() == 'on-match next' for line in lines), lines
    # ON_MATCH_GOTO with a target sequence -> 'on-match goto 20'
    run_cmd.reset_mock()
    rm_hdlr('ROUTE_MAP', 'RM_OMG|10',
            {'route_operation': 'permit', 'set_on_match_action': 'ON_MATCH_GOTO',
             'set_on_match_goto': '20'})
    lines = _collect_vtysh_lines(run_cmd)
    assert any(line.strip() == 'on-match goto 20' for line in lines), lines
    # removing the action -> the matching 'no' form
    run_cmd.reset_mock()
    rm_hdlr('ROUTE_MAP', 'RM_OMG|10', {'route_operation': 'permit'})
    lines = _collect_vtysh_lines(run_cmd)
    assert any(line.strip() == 'no on-match goto 20' for line in lines), lines
    run_cmd.reset_mock()
    rm_hdlr('ROUTE_MAP', 'RM_OMN|10', {'route_operation': 'permit'})
    lines = _collect_vtysh_lines(run_cmd)
    assert any(line.strip() == 'no on-match next' for line in lines), lines


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_group_rerender_after_delete(run_cmd):
    """Regression (sonic-buildimage#28482): a listen-range peer-group re-created after a delete
    must re-render its attributes (e.g. update-source), not silently drop them because a stale
    cache row made the incremental diff resolve every field to 'no change'."""
    daemon = _make_daemon()
    # The real swsscommon ConfigDBConnector.serialize_key joins a key tuple with '|'; the test
    # mock does not, so make it realistic -- the peer-group cache-eviction path reconstructs the
    # cache key via serialize_key((vrf, pg)), and it must match the stored 'vrf|pg' key.
    daemon.config_db.serialize_key = lambda key_tuple: '|'.join(key_tuple)
    _seed_bgp_asn(daemon, '100')
    pg_hdlr = _handler(daemon, 'BGP_PEER_GROUP')
    pg_data = {'asn': '100', 'local_addr': '1.1.1.1'}

    run_cmd.reset_mock()
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', dict(pg_data))
    assert 'neighbor PG1 update-source 1.1.1.1' in _collect_vtysh_lines(run_cmd), \
        'update-source missing on initial peer-group create'

    # delete the peer-group
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', None)

    # re-create: attributes must be programmed again (pre-fix they were dropped)
    run_cmd.reset_mock()
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', dict(pg_data))
    assert 'neighbor PG1 update-source 1.1.1.1' in _collect_vtysh_lines(run_cmd), \
        'update-source dropped on peer-group re-create (cache not evicted on delete)'


def _fake_config_db(daemon, db):
    """Back the daemon's CONFIG_DB reads with ``{table: {key_tuple: row}}``."""
    daemon.config_db.serialize_key = lambda key_tuple: '|'.join(key_tuple)
    daemon.config_db.get_table = lambda table: copy.deepcopy(db.get(table, {}))
    daemon.config_db.get_entry = lambda table, key: copy.deepcopy(db.get(table, {}).get(key, {}))


class _FakeBgpd:
    """Fails 'neighbor <peer> peer-group <pg>' as bgpd does when <pg> does not exist,
    when the peer is in another group, or when neither the peer nor the group has a remote-as.
    Fails 'no neighbor <pg>' while <pg> has a listen range, and a listen range that is in another group."""
    def __init__(self):
        self.groups = set()
        self.remote_as = set()
        self.members = {}
        self.listen_ranges = {}

    def __call__(self, table, argv, *args, **kwargs):
        cmd = argv[-1].strip() if isinstance(argv, list) else ''
        words = cmd.split()
        if len(words) == 3 and words[0] == 'neighbor' and words[2] == 'peer-group':
            self.groups.add(words[1])
        elif len(words) == 4 and words[0] == 'neighbor' and words[2] == 'peer-group':
            if (words[3] not in self.groups or not {words[1], words[3]} & self.remote_as or
                    self.members.get(words[1], words[3]) != words[3]):
                return False
            self.members[words[1]] = words[3]
        elif len(words) == 4 and words[0] == 'neighbor' and words[2] == 'remote-as':
            self.remote_as.add(words[1])
        elif len(words) == 3 and words[:2] == ['no', 'neighbor']:
            if words[2] in self.listen_ranges.values():
                return False
            self.remote_as.discard(words[2])
            self.members = {nbr: pg for nbr, pg in self.members.items() if words[2] not in (nbr, pg)}
        elif words[:2] == ['no', 'neighbor'] and words[3] == 'remote-as':
            self.remote_as.discard(words[2])
        elif words[:3] == ['bgp', 'listen', 'range']:
            return words[5] in self.groups and self.listen_ranges.setdefault(words[3], words[5]) == words[5]
        elif words[:4] == ['no', 'bgp', 'listen', 'range']:
            if self.listen_ranges.get(words[4]) != words[6]:
                return False
            del self.listen_ranges[words[4]]
        return True


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_neighbor_af_cache_cleared_on_delete(run_cmd):
    """Deleting a neighbor must evict every BGP_NEIGHBOR_AF cache row, l2vpn_evpn included."""
    daemon = _make_daemon()
    _fake_config_db(daemon, {})
    _seed_bgp_asn(daemon, '100')
    nbr_hdlr = _handler(daemon, 'BGP_NEIGHBOR')
    af_hdlr = _handler(daemon, 'BGP_NEIGHBOR_AF')
    nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', {'asn': '200'})
    af_hdlr('BGP_NEIGHBOR_AF', 'default|10.0.0.1|l2vpn_evpn', {'admin_status': 'true'})
    nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', None)
    assert not [k for k in daemon.table_data_cache if '10.0.0.1' in k], daemon.table_data_cache

    run_cmd.reset_mock()
    nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', {'asn': '200'})
    af_hdlr('BGP_NEIGHBOR_AF', 'default|10.0.0.1|l2vpn_evpn', {'admin_status': 'true'})
    assert 'neighbor 10.0.0.1 activate' in _collect_vtysh_lines(run_cmd)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_type_readd_reapplies_neighbor_af(run_cmd):
    """A neighbor re-created via peer_type (no asn) must re-apply its BGP_NEIGHBOR_AF rows,
    l2vpn_evpn included (not only ipv4/ipv6 unicast)."""
    daemon = _make_daemon()
    _fake_config_db(daemon, {'BGP_NEIGHBOR_AF': {
        ('default', '10.0.0.1', 'l2vpn_evpn'): {'admin_status': 'true'}}})
    _seed_bgp_asn(daemon, '100')
    nbr_hdlr = _handler(daemon, 'BGP_NEIGHBOR')
    nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', {'peer_type': 'external'})
    nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', None)

    run_cmd.reset_mock()
    nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', {'peer_type': 'external'})
    lines = _collect_vtysh_lines(run_cmd)
    assert 'neighbor 10.0.0.1 remote-as external' in lines, lines
    assert 'address-family l2vpn evpn' in lines, lines
    assert 'neighbor 10.0.0.1 activate' in lines, lines


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_remote_as_swap_recreates(run_cmd):
    """Swapping asn/peer_type/peer_group_name makes bgpd drop and re-create the peer, so the
    whole row and its BGP_NEIGHBOR_AF rows must be rendered again."""
    for old, new in [({'peer_type': 'external'}, {'peer_group_name': 'PG1'}),
                     ({'asn': '300'}, {'peer_group_name': 'PG1'}),
                     ({'asn': '300'}, {'peer_type': 'external'})]:
        run_cmd.reset_mock()
        daemon = _make_daemon()
        old_row, new_row = dict(old, local_addr='1.1.1.1'), dict(new, local_addr='1.1.1.1')
        db = {'BGP_NEIGHBOR': {('default', '10.0.0.1'): old_row},
              'BGP_NEIGHBOR_AF': {('default', '10.0.0.1', 'ipv4_unicast'): {'admin_status': 'true'}}}
        _fake_config_db(daemon, db)
        _seed_bgp_asn(daemon, '100')
        _handler(daemon, 'BGP_PEER_GROUP')('BGP_PEER_GROUP', 'default|PG1', {'asn': '200'})
        nbr_hdlr = _handler(daemon, 'BGP_NEIGHBOR')
        nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', dict(old_row))

        run_cmd.reset_mock()
        db['BGP_NEIGHBOR'][('default', '10.0.0.1')] = new_row
        nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', dict(new_row))
        lines = _collect_vtysh_lines(run_cmd)
        if 'peer_type' in new:
            assert 'neighbor 10.0.0.1 remote-as external' in lines, (old, lines)
        else:
            assert 'neighbor 10.0.0.1 peer-group PG1' in lines, (old, lines)
            assert '10.0.0.1' in daemon.bgp_peer_group['default']['PG1'].ref_nbrs, old
        assert 'neighbor 10.0.0.1 update-source 1.1.1.1' in lines, (old, lines)
        assert 'neighbor 10.0.0.1 activate' in lines, (old, lines)
        assert daemon.table_data_cache['BGP_NEIGHBOR&&default|10.0.0.1'] == new_row, old


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_drop_recreates_remaining_row(run_cmd):
    """'no neighbor X peer-group' and 'no neighbor X remote-as' make bgpd drop the peer, so a
    row that still names a remote-as, type or group must be rendered again."""
    for peer, old, new, expect in [
            ('10.0.0.1', {'asn': '300', 'peer_group_name': 'PG1'}, {'asn': '300'},
             ['neighbor 10.0.0.1 remote-as 300']),
            ('10.0.0.1', {'asn': '300', 'peer_group_name': 'PG1'}, {'peer_group_name': 'PG1'},
             ['neighbor 10.0.0.1 peer-group PG1']),
            ('Ethernet0', {'peer_group_name': 'PG1'}, {'peer_type': 'external'},
             ['neighbor Ethernet0 interface', 'neighbor Ethernet0 remote-as external']),
            ('Ethernet0', {'asn': '300'}, {'peer_type': 'external'},
             ['no neighbor Ethernet0', 'neighbor Ethernet0 interface', 'neighbor Ethernet0 remote-as external']),
            ('Ethernet0', {'asn': '300', 'peer_group_name': 'PG1'}, {'peer_group_name': 'PG1'},
             ['no neighbor Ethernet0', 'neighbor Ethernet0 interface', 'neighbor Ethernet0 peer-group PG1'])]:
        run_cmd.reset_mock()
        daemon = _make_daemon()
        old_row, new_row = dict(old, local_addr='1.1.1.1'), dict(new, local_addr='1.1.1.1')
        db = {'BGP_NEIGHBOR': {('default', peer): old_row},
              'BGP_NEIGHBOR_AF': {('default', peer, 'ipv4_unicast'): {'admin_status': 'true'}}}
        _fake_config_db(daemon, db)
        _seed_bgp_asn(daemon, '100')
        _handler(daemon, 'BGP_PEER_GROUP')('BGP_PEER_GROUP', 'default|PG1', {'asn': '200'})
        nbr_hdlr = _handler(daemon, 'BGP_NEIGHBOR')
        nbr_hdlr('BGP_NEIGHBOR', 'default|' + peer, dict(old_row))

        run_cmd.reset_mock()
        db['BGP_NEIGHBOR'][('default', peer)] = new_row
        nbr_hdlr('BGP_NEIGHBOR', 'default|' + peer, dict(new_row))
        lines = _collect_vtysh_lines(run_cmd)
        for line in expect + ['neighbor {} update-source 1.1.1.1'.format(peer),
                              'neighbor {} activate'.format(peer)]:
            assert line in lines, (peer, old, new, lines)
        assert [line for line in lines if line in expect][-len(expect):] == expect, (peer, old, new, lines)
        assert daemon.table_data_cache['BGP_NEIGHBOR&&default|' + peer] == new_row, (peer, old)


@pytest.mark.parametrize('first', ['group exists', 'neighbor', 'group'])
@pytest.mark.parametrize('nbr_asn, pg2', [({}, {'asn': '300'}), ({'asn': '300'}, {'local_addr': '2.2.2.2'})])
@pytest.mark.parametrize('peer', ['10.0.0.1', 'Ethernet0'])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_group_change_recreates(run_cmd, peer, nbr_asn, pg2, first):
    """bgpd refuses to move a peer to another peer-group, so the neighbor must be deleted and
    rendered again, whichever of the new group and the neighbor frrcfgd sees first."""
    bgpd = run_cmd.side_effect = _FakeBgpd()
    daemon = _make_daemon()
    old_row = dict(nbr_asn, peer_group_name='PG1', local_addr='1.1.1.1')
    new_row = dict(old_row, peer_group_name='PG2')
    db = {'BGP_NEIGHBOR': {('default', peer): old_row},
          'BGP_NEIGHBOR_AF': {('default', peer, 'ipv4_unicast'): {'admin_status': 'true'}}}
    _fake_config_db(daemon, db)
    _seed_bgp_asn(daemon, '100')
    pg_hdlr, nbr_hdlr = _handler(daemon, 'BGP_PEER_GROUP'), _handler(daemon, 'BGP_NEIGHBOR')
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'asn': '200'})
    nbr_hdlr('BGP_NEIGHBOR', 'default|' + peer, dict(old_row))
    assert bgpd.members == {peer: 'PG1'}

    events = [lambda: pg_hdlr('BGP_PEER_GROUP', 'default|PG2', dict(pg2)),
              lambda: nbr_hdlr('BGP_NEIGHBOR', 'default|' + peer, dict(new_row))]
    if first == 'group exists':
        events.pop(0)()
    elif first == 'neighbor':
        events.reverse()
    run_cmd.reset_mock()
    db['BGP_NEIGHBOR'][('default', peer)] = new_row
    for event in events:
        event()
    lines = _collect_vtysh_lines(run_cmd)
    assert bgpd.members == {peer: 'PG2'}, lines
    assert lines.count('no neighbor ' + peer) == 1, lines
    lines = lines[lines.index('no neighbor ' + peer):]
    assert 'neighbor {} update-source 1.1.1.1'.format(peer) in lines, lines
    assert 'neighbor {} activate'.format(peer) in lines, lines
    assert daemon.bgp_peer_group['default']['PG1'].ref_nbrs == set()
    assert daemon.bgp_peer_group['default']['PG2'].ref_nbrs == {peer}
    assert daemon.table_data_cache['BGP_NEIGHBOR&&default|' + peer] == new_row


@pytest.mark.parametrize('pg1', [{'local_addr': '2.2.2.2'}, {'peer_type': 'external'}, None])
@pytest.mark.parametrize('peer', ['10.0.0.1', 'Ethernet0'])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_group_change_after_old_group_change(run_cmd, peer, pg1):
    """bgpd keeps the members of a group that loses or swaps its remote-as, or that it refuses
    to delete because of a listen range, so moving one still needs a delete."""
    bgpd = run_cmd.side_effect = _FakeBgpd()
    daemon = _make_daemon()
    new_row = {'asn': '300', 'peer_group_name': 'PG2'}
    db = {'BGP_NEIGHBOR': {('default', peer): new_row}}
    _fake_config_db(daemon, db)
    _seed_bgp_asn(daemon, '100')
    pg_hdlr, nbr_hdlr = _handler(daemon, 'BGP_PEER_GROUP'), _handler(daemon, 'BGP_NEIGHBOR')
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'asn': '200'})
    _handler(daemon, 'BGP_GLOBALS_LISTEN_PREFIX')(
        'BGP_GLOBALS_LISTEN_PREFIX', 'default|10.9.0.0/24', {'peer_group': 'PG1'})
    nbr_hdlr('BGP_NEIGHBOR', 'default|' + peer, {'asn': '300', 'peer_group_name': 'PG1'})
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', pg1)
    assert bgpd.members == {peer: 'PG1'}
    pg_hdlr('BGP_PEER_GROUP', 'default|PG2', {'asn': '300'})
    nbr_hdlr('BGP_NEIGHBOR', 'default|' + peer, dict(new_row))
    assert bgpd.members == {peer: 'PG2'}, _collect_vtysh_lines(run_cmd)


@pytest.mark.parametrize('peer', ['10.0.0.1', 'Ethernet0'])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_group_removal_after_group_lost_remote_as(run_cmd, peer):
    """bgpd keeps the members of a group that loses its remote-as, so a neighbor that then
    leaves the group must be deleted and rendered again."""
    bgpd = run_cmd.side_effect = _FakeBgpd()
    daemon = _make_daemon()
    db = {'BGP_NEIGHBOR': {('default', peer): {'asn': '300'}},
          'BGP_NEIGHBOR_AF': {('default', peer, 'ipv4_unicast'): {'admin_status': 'true'}}}
    _fake_config_db(daemon, db)
    _seed_bgp_asn(daemon, '100')
    pg_hdlr, nbr_hdlr = _handler(daemon, 'BGP_PEER_GROUP'), _handler(daemon, 'BGP_NEIGHBOR')
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'asn': '200'})
    nbr_hdlr('BGP_NEIGHBOR', 'default|' + peer, {'asn': '300', 'peer_group_name': 'PG1'})
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'local_addr': '2.2.2.2'})
    assert bgpd.members == {peer: 'PG1'}

    run_cmd.reset_mock()
    nbr_hdlr('BGP_NEIGHBOR', 'default|' + peer, {'asn': '300'})
    lines = _collect_vtysh_lines(run_cmd)
    assert bgpd.members == {}, lines
    lines = lines[lines.index('no neighbor ' + peer):]
    assert 'neighbor {} remote-as 300'.format(peer) in lines, lines
    assert 'neighbor {} activate'.format(peer) in lines, lines


@pytest.mark.parametrize('first', ['group exists', 'range', 'group'])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_listen_range_peer_group_change(run_cmd, first):
    """bgpd refuses a listen range that is in another peer-group, so it must be removed from the
    old one, whichever of the new group and the range frrcfgd sees first."""
    bgpd = run_cmd.side_effect = _FakeBgpd()
    daemon = _make_daemon()
    db = {}
    _fake_config_db(daemon, db)
    _seed_bgp_asn(daemon, '100')
    pg_hdlr = _handler(daemon, 'BGP_PEER_GROUP')
    set_range = lambda pg: _handler(daemon, 'BGP_GLOBALS_LISTEN_PREFIX')(
        'BGP_GLOBALS_LISTEN_PREFIX', 'default|10.9.0.0/24', {'peer_group': pg})
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'asn': '200'})
    set_range('PG1')
    assert bgpd.listen_ranges == {'10.9.0.0/24': 'PG1'}

    events = [lambda: pg_hdlr('BGP_PEER_GROUP', 'default|PG2', {'asn': '300'}), lambda: set_range('PG2')]
    if first == 'group exists':
        events.pop(0)()
    elif first == 'range':
        events.reverse()
    db['BGP_GLOBALS_LISTEN_PREFIX'] = {('default', '10.9.0.0/24'): {'peer_group': 'PG2'}}
    for event in events:
        event()
    assert bgpd.listen_ranges == {'10.9.0.0/24': 'PG2'}, _collect_vtysh_lines(run_cmd)
    set_range('PG1')
    assert bgpd.listen_ranges == {'10.9.0.0/24': 'PG1'}


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_group_remote_as_swap_recreates(run_cmd):
    """A peer-group swapping asn for peer_type is re-rendered, with its members."""
    daemon = _make_daemon()
    db = {'BGP_PEER_GROUP': {('default', 'PG1'): {'asn': '200', 'local_addr': '1.1.1.1'}},
          'BGP_NEIGHBOR': {('default', '10.0.0.1'): {'peer_group_name': 'PG1'}}}
    _fake_config_db(daemon, db)
    _seed_bgp_asn(daemon, '100')
    pg_hdlr = _handler(daemon, 'BGP_PEER_GROUP')
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'asn': '200', 'local_addr': '1.1.1.1'})

    run_cmd.reset_mock()
    db['BGP_PEER_GROUP'][('default', 'PG1')] = {'peer_type': 'external', 'local_addr': '1.1.1.1'}
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'peer_type': 'external', 'local_addr': '1.1.1.1'})
    lines = _collect_vtysh_lines(run_cmd)
    assert 'neighbor PG1 remote-as external' in lines, lines
    assert 'neighbor PG1 update-source 1.1.1.1' in lines, lines
    assert 'neighbor 10.0.0.1 peer-group PG1' in lines, lines
    assert '10.0.0.1' in daemon.bgp_peer_group['default']['PG1'].ref_nbrs


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_group_peer_type_update_reapplies_neighbors(run_cmd):
    """Giving an existing peer-group a peer_type must re-bind neighbors bgpd rejected
    while the group had no remote-as."""
    run_cmd.side_effect = _FakeBgpd()
    daemon = _make_daemon()
    db = {'BGP_NEIGHBOR': {('default', '10.0.0.1'): {'peer_group_name': 'PG1'}}}
    _fake_config_db(daemon, db)
    _seed_bgp_asn(daemon, '100')
    pg_hdlr = _handler(daemon, 'BGP_PEER_GROUP')
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'local_addr': '1.1.1.1'})
    _handler(daemon, 'BGP_NEIGHBOR')('BGP_NEIGHBOR', 'default|10.0.0.1', {'peer_group_name': 'PG1'})

    run_cmd.reset_mock()
    pg_hdlr('BGP_PEER_GROUP', 'default|PG1', {'local_addr': '1.1.1.1', 'peer_type': 'external'})
    assert 'neighbor 10.0.0.1 peer-group PG1' in _collect_vtysh_lines(run_cmd)
    assert '10.0.0.1' in daemon.bgp_peer_group['default']['PG1'].ref_nbrs


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_device_metadata_zebra_knobs(run_cmd):
    """nexthop_group_keep_time must apply at runtime, not only via the boot-time template
    render -- a CONFIG_DB write should reach FRR without a config reload.

    Each is opt-in: absent emits nothing and leaves FRR's own default (180s retention for
    nexthop groups), so upgrading changes no existing installation. See
    sonic-buildimage#28482."""
    daemon = _make_daemon()
    md_hdlr = _handler(daemon, 'DEVICE_METADATA')

    # Nothing set -> frrcfgd must not touch either knob.
    md_hdlr('DEVICE_METADATA', 'localhost', {'bgp_asn': '100'})
    lines = _collect_vtysh_lines(run_cmd)
    assert not any('nexthop-group keep' in line for line in lines), lines
    assert not any('nexthop kernel' in line for line in lines), lines

    # nexthop_group_keep_time -> 'zebra nexthop-group keep <N>'
    run_cmd.reset_mock()
    md_hdlr('DEVICE_METADATA', 'localhost',
            {'bgp_asn': '100', 'nexthop_group_keep_time': '1'})
    lines = _collect_vtysh_lines(run_cmd)
    assert any(line.strip() == 'zebra nexthop-group keep 1' for line in lines), lines

    # zebra_nexthop only takes effect at boot (its YANG says so; bgpcfgd likewise renders
    # it from the template only), so a runtime write must not toggle it live.
    run_cmd.reset_mock()
    md_hdlr('DEVICE_METADATA', 'localhost',
            {'bgp_asn': '100', 'zebra_nexthop': 'disabled'})
    lines = _collect_vtysh_lines(run_cmd)
    assert not any('nexthop kernel' in line for line in lines), lines


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_device_metadata_suppress_fib_pending(run_cmd):
    """suppress-fib-pending is rendered in the default BGP instance only, framed with that
    instance's local_asn as the startup template does.

    DEVICE_METADATA stays the single source of truth: it is what `config
    suppress-fib-pending` writes and what route_check.py reads."""
    daemon = _make_daemon()
    md_hdlr = _handler(daemon, 'DEVICE_METADATA')

    # Absent -> nothing emitted.
    md_hdlr('DEVICE_METADATA', 'localhost', {'bgp_asn': '100'})
    assert not any('suppress-fib-pending' in line for line in _collect_vtysh_lines(run_cmd))

    # No default BGP instance yet -> defer.
    run_cmd.reset_mock()
    md_hdlr('DEVICE_METADATA', 'localhost',
            {'bgp_asn': '100', 'suppress-fib-pending': 'enabled'})
    assert not any('suppress-fib-pending' in line for line in _collect_vtysh_lines(run_cmd))

    # Creating the default instance applies it, under that instance's own ASN.
    run_cmd.reset_mock()
    _seed_bgp_asn(daemon, '200')
    lines = _collect_vtysh_lines(run_cmd)
    assert 'router bgp 200 vrf default' in lines, lines
    assert 'bgp suppress-fib-pending' in [line.strip() for line in lines], lines

    # disabled -> the 'no' form
    run_cmd.reset_mock()
    md_hdlr('DEVICE_METADATA', 'localhost',
            {'bgp_asn': '100', 'suppress-fib-pending': 'disabled'})
    lines = [line.strip() for line in _collect_vtysh_lines(run_cmd)]
    assert 'no bgp suppress-fib-pending' in lines, lines

    # enabled, then removed -> back to the default (disabled), as after a restart
    md_hdlr('DEVICE_METADATA', 'localhost',
            {'bgp_asn': '100', 'suppress-fib-pending': 'enabled'})
    run_cmd.reset_mock()
    md_hdlr('DEVICE_METADATA', 'localhost', {'bgp_asn': '100'})
    lines = [line.strip() for line in _collect_vtysh_lines(run_cmd)]
    assert 'no bgp suppress-fib-pending' in lines, lines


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


evpn_af_data = [
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'local_asn': 100},
                       conf_bgp_dft_cmd('default', 100), False, conf_no_bgp_cmd('default', 100), None, None, None),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|l2vpn_evpn', {'use_es_l3nhg': 'false'},
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['no use-es-l3nhg'], False,
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['use-es-l3nhg']),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|l2vpn_evpn', {'evpn_rd': '10.0.0.1:101'},
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['{}rd 10.0.0.1:101'], ignore_tail=None),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|l2vpn_evpn', {'flooding': 'disable'},
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['{}flooding disable']),
]

def test_bgp_evpn_af():
    data_set_del_test(evpn_af_data)

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('steps', [
    # evpn_rd takes priority over route-distinguisher, as in the boot template.
    [({'route-distinguisher': '10.0.0.1:1'}, 'rd 10.0.0.1:1'),
     ({'route-distinguisher': '10.0.0.1:1', 'evpn_rd': '10.0.0.2:2'}, 'rd 10.0.0.2:2'),
     ({'route-distinguisher': '10.0.0.1:1'}, 'rd 10.0.0.1:1'),
     ({}, 'no rd 10.0.0.1:1')],
    [({'evpn_rd': '10.0.0.2:2'}, 'rd 10.0.0.2:2'),
     ({'evpn_rd': '10.0.0.2:2', 'route-distinguisher': '10.0.0.1:1'}, None),
     ({}, 'no rd 10.0.0.2:2')],
    [({'evpn_rd': '10.0.0.2:2'}, 'rd 10.0.0.2:2'),
     ({'route-distinguisher': '10.0.0.1:1'}, 'rd 10.0.0.1:1'),
     ({'evpn_rd': '10.0.0.3:3'}, 'rd 10.0.0.3:3')],
])
def test_bgp_evpn_rd_transitions(run_cmd, steps):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = dict(daemon.table_handler_list)
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': '100'})
    for row, expected in steps:
        run_cmd.reset_mock()
        hdlr['BGP_GLOBALS_AF']('BGP_GLOBALS_AF', 'default|l2vpn_evpn', dict(row) or None)
        rd_cmds = [call[0][1][-1] for call in run_cmd.call_args_list
                   if call[0][1][-1].startswith(('rd ', 'no rd '))]
        assert rd_cmds == ([expected] if expected else []), (row, rd_cmds)

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_evpn_rd_failure_keeps_other_fields(run_cmd):
    """A rejected rd doesn't stop the other fields of the same row."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.side_effect = lambda table, cmd, *args, **kwargs: not cmd[-1].startswith('rd ')
    daemon = BGPConfigDaemon()
    hdlr = dict(daemon.table_handler_list)
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': '100'})
    run_cmd.reset_mock()
    hdlr['BGP_GLOBALS_AF']('BGP_GLOBALS_AF', 'default|l2vpn_evpn',
                           {'evpn_rd': '10.0.0.1:1', 'advertise-all-vni': 'true'})
    last = [call[0][1][-1] for call in run_cmd.call_args_list]
    assert 'rd 10.0.0.1:1' in last and 'advertise-all-vni' in last

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_rd_ignored_outside_evpn(run_cmd):
    """RD fields on a non-EVPN row (YANG refuses them) send no rd command."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = dict(daemon.table_handler_list)
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': '100'})
    run_cmd.reset_mock()
    hdlr['BGP_GLOBALS_AF']('BGP_GLOBALS_AF', 'default|ipv4_unicast', {'evpn_rd': '10.0.0.1:1'})
    assert not [c for c in run_cmd.call_args_list if c[0][1][-1].startswith(('rd ', 'no rd '))]

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('table, key, prefix', [
    ('BGP_GLOBALS_EVPN_RT', 'default|l2vpn_evpn|65001:100', []),
    ('BGP_GLOBALS_EVPN_VNI_RT', 'default|l2vpn_evpn|100|65001:100', ['vni 100']),
])
def test_bgp_evpn_rt_type_change(run_cmd, table, key, prefix):
    """Changing route-target-type removes the direction that is no longer set."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = dict(daemon.table_handler_list)
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': '100'})
    hdlr[table](table, key, {'route-target-type': 'both'})
    run_cmd.reset_mock()
    hdlr[table](table, key, {'route-target-type': 'export'})
    cmds = [arg for c in run_cmd.call_args_list for arg in c[0][1][1:] if arg != '-c']
    assert cmds == (['configure terminal', 'router bgp 100 vrf default', 'address-family l2vpn evpn'] + prefix +
                    ['route-target export 65001:100', 'no route-target import 65001:100'])

@pytest.mark.parametrize('af_val, expected, unexpected', [
    ({'evpn_rd': '10.0.0.2:2', 'route-distinguisher': '10.0.0.1:1'}, ['rd 10.0.0.2:2'], ['rd 10.0.0.1:1']),
    ({'route-distinguisher': '10.0.0.1:1'}, ['rd 10.0.0.1:1'], []),
    ({'use_es_l3nhg': 'false', 'flooding': 'disable'}, ['no use-es-l3nhg', 'flooding disable'], []),
    ({'use_es_l3nhg': 'true'}, [], ['use-es-l3nhg']),
    ({'dad-enabled': 'false'}, ['no dup-addr-detection'], []),
    ({'dad-enabled': 'true', 'dad-max-moves': '5', 'dad-time': '180'},
     ['dup-addr-detection max-moves 5 time 180'], ['no dup-addr-detection']),
])
def test_bgp_evpn_template(af_val, expected, unexpected):
    import os
    from jinja2 import Environment, FileSystemLoader
    template_dir = os.path.join(os.path.dirname(__file__), '..', 'templates', 'bgpd')
    env = Environment(loader=FileSystemLoader(template_dir))
    out = env.get_template('bgpd.conf.db.addr_family.evpn.j2').render(af_val=af_val)
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    for line in expected:
        assert line in lines, out
    for line in unexpected:
        assert line not in lines, out


def _nht_vtysh_args(run_cmd):
    """vtysh commands of each call, without the 'vtysh' and '-c' tokens."""
    return [[arg for arg in call[0][1][1:] if arg != '-c'] for call in run_cmd.call_args_list]

def _nht_handler(daemon):
    return [h for t, h in daemon.table_handler_list if t == 'NEXTHOP_TRACKING'][0]

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nht_resolve_via_default(run_cmd):
    """Both forms are sent, and a delete restores the boot default."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, BgpdClientMgr
    run_cmd.return_value = True
    assert BgpdClientMgr.TABLE_DAEMON['NEXTHOP_TRACKING'] == ['mgmtd']

    for cloudtype, v4_default in (('', 'ip nht resolve-via-default'),
                                  ('Public', 'no ip nht resolve-via-default')):
        daemon = BGPConfigDaemon()
        daemon.metadata_handler('DEVICE_METADATA', 'localhost', {'cloudtype': cloudtype})
        hdlr = _nht_handler(daemon)

        run_cmd.reset_mock()
        hdlr('NEXTHOP_TRACKING', 'default', {'ipv4_resolve_via_default': 'false',
                                             'ipv6_resolve_via_default': 'true'})
        assert sorted(_nht_vtysh_args(run_cmd)) == [
            ['configure terminal', 'ipv6 nht resolve-via-default'],
            ['configure terminal', 'no ip nht resolve-via-default']]

        run_cmd.reset_mock()
        hdlr('NEXTHOP_TRACKING', 'default', None)
        assert sorted(_nht_vtysh_args(run_cmd)) == sorted([
            ['configure terminal', v4_default],
            ['configure terminal', 'no ipv6 nht resolve-via-default']])

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nht_user_vrf(run_cmd):
    """A user VRF runs under "vrf <name>", and a delete restores zebra's default (enabled)."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    daemon.metadata_handler('DEVICE_METADATA', 'localhost', {'cloudtype': 'Public'})
    hdlr = _nht_handler(daemon)

    run_cmd.reset_mock()
    hdlr('NEXTHOP_TRACKING', 'Vrf_blue', {'ipv4_resolve_via_default': 'false',
                                          'ipv6_resolve_via_default': 'false'})
    assert sorted(_nht_vtysh_args(run_cmd)) == [
        ['configure terminal', 'vrf Vrf_blue', 'no ip nht resolve-via-default'],
        ['configure terminal', 'vrf Vrf_blue', 'no ipv6 nht resolve-via-default']]

    run_cmd.reset_mock()
    hdlr('NEXTHOP_TRACKING', 'Vrf_blue', None)
    assert sorted(_nht_vtysh_args(run_cmd)) == [
        ['configure terminal', 'vrf Vrf_blue', 'ip nht resolve-via-default'],
        ['configure terminal', 'vrf Vrf_blue', 'ipv6 nht resolve-via-default']]


@pytest.mark.parametrize('mode,pfx,af', [('IPv4', '10.0.0.0/24', 'ip'),
                                         ('IPv6', 'fc00::/64', 'ipv6')])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_route_map_match_next_hop_set_uses_prefix_set_af(run_cmd, mode, pfx, af):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    hdlr = dict(daemon.table_handler_list)

    hdlr['PREFIX_SET']('PREFIX_SET', 'NH_SET', {'mode': mode})
    hdlr['PREFIX']('PREFIX', 'NH_SET|10|%s|exact' % pfx, {'action': 'permit'})
    run_cmd.reset_mock()
    hdlr['ROUTE_MAP']('ROUTE_MAP', 'RM_NH|10',
                      {'route_operation': 'permit', 'match_next_hop_set': 'NH_SET'})

    cmds = [arg for call in run_cmd.call_args_list for arg in call[0][1]]
    assert 'match %s next-hop prefix-list NH_SET' % af in cmds


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_srv6_ua_sid(run_cmd):
    """uA SIDs render like bgpcfgd: interface is required, adj becomes the nexthop."""
    daemon = _make_daemon()
    sid_hdlr = _handler(daemon, 'SRV6_MY_SIDS')
    sid_hdlr('SRV6_MY_SIDS', 'loc1|fcbb:bbbb:1:fe01::/64',
             {'action': 'uA', 'interface': 'Ethernet0', 'adj': '2001:db8::1'})
    sid_hdlr('SRV6_MY_SIDS', 'loc1|fcbb:bbbb:1:fe02::/64',
             {'action': 'uA', 'interface': 'Ethernet4'})
    lines = [line.strip() for line in _collect_vtysh_lines(run_cmd)]
    assert ('sid fcbb:bbbb:1:fe01::/64 locator loc1 behavior uA interface Ethernet0 '
            'nexthop 2001:db8::1') in lines, lines
    assert 'sid fcbb:bbbb:1:fe02::/64 locator loc1 behavior uA interface Ethernet4' in lines, lines

    run_cmd.reset_mock()
    with patch('frrcfgd.frrcfgd.syslog.syslog') as log:
        sid_hdlr('SRV6_MY_SIDS', 'loc1|fcbb:bbbb:1:fe03::/64', {'action': 'uA'})
        sid_hdlr('SRV6_MY_SIDS', 'loc1|fcbb:bbbb:1:fe04::/64', {'action': 'uB'})
    assert not _collect_vtysh_lines(run_cmd)
    errors = [c[0][1] for c in log.call_args_list if c[0][0] == 3]
    assert any('interface' in msg and 'fe03' in msg for msg in errors), errors
    assert any('uB' in msg for msg in errors), errors
