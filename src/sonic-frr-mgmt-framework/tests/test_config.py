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


# ---------------------------------------------------------------------------
# COMMUNITY_SET tests
# ---------------------------------------------------------------------------
community_set_data = [
    # Standard community-list with permit action, ALL match
    CmdMapTestInfo('COMMUNITY_SET', 'comm1',
                   {'set_type': 'STANDARD', 'match_action': 'ALL',
                    'community_member': ['1:1', '2:2'], 'action': 'permit'},
                   [conf_cmd, 'bgp community-list standard comm1 permit 1:1 2:2'],
                   False,
                   [conf_cmd, 'no bgp community-list standard comm1']),
    # Standard community-list with deny action, ALL match
    CmdMapTestInfo('COMMUNITY_SET', 'comm2',
                   {'set_type': 'STANDARD', 'match_action': 'ALL',
                    'community_member': ['3:3'], 'action': 'deny'},
                   [conf_cmd, 'bgp community-list standard comm2 deny 3:3'],
                   False,
                   [conf_cmd, 'no bgp community-list standard comm2']),
]


def test_community_set():
    data_set_del_test(community_set_data)


# ---------------------------------------------------------------------------
# LARGE_COMMUNITY_SET tests
# ---------------------------------------------------------------------------
large_community_set_data = [
    CmdMapTestInfo('LARGE_COMMUNITY_SET', 'lc1',
                   {'set_type': 'STANDARD', 'match_action': 'ALL',
                    'community_member': ['65000:1:1', '65000:1:2'], 'action': 'permit'},
                   [conf_cmd, 'bgp large-community-list standard lc1 permit 65000:1:1 65000:1:2'],
                   False,
                   [conf_cmd, 'no bgp large-community-list standard lc1']),
]


def test_large_community_set():
    data_set_del_test(large_community_set_data)


# ---------------------------------------------------------------------------
# Route-map community feature tests
# ---------------------------------------------------------------------------
# Helper matching the existing conf_bgp_cmd style
conf_rm_cmd = lambda name, op, seq: [conf_cmd, 'route-map {} {} {}'.format(name, op, seq)]

route_map_community_data = [
    # --- RMAP1: set community additive ---
    CmdMapTestInfo('ROUTE_MAP', 'RMAP1|10',
                   {'route_operation': 'permit'},
                   conf_rm_cmd('RMAP1', 'permit', '10'),
                   False, [conf_cmd, 'no route-map RMAP1 permit 10'],
                   None, None, None),
    CmdMapTestInfo('ROUTE_MAP', 'RMAP1|10',
                   {'set_community_inline': ['5:6', '10:20'], 'set_community_additive': 'true'},
                   conf_rm_cmd('RMAP1', 'permit', '10') + ['{}set community 5:6 10:20 additive'],
                   False,
                   conf_rm_cmd('RMAP1', 'permit', '10') + ['no set community 5:6 10:20'],
                   None, ['bgpd']),
    # --- RMAP2: set community none ---
    CmdMapTestInfo('ROUTE_MAP', 'RMAP2|10',
                   {'route_operation': 'permit'},
                   conf_rm_cmd('RMAP2', 'permit', '10'),
                   False, [conf_cmd, 'no route-map RMAP2 permit 10'],
                   None, None, None),
    CmdMapTestInfo('ROUTE_MAP', 'RMAP2|10',
                   {'set_community_inline': ['none']},
                   conf_rm_cmd('RMAP2', 'permit', '10') + ['{}set community none'],
                   False, None, None, ['bgpd']),
    # --- RMAP3: set extcommunity none ---
    CmdMapTestInfo('ROUTE_MAP', 'RMAP3|10',
                   {'route_operation': 'permit'},
                   conf_rm_cmd('RMAP3', 'permit', '10'),
                   False, [conf_cmd, 'no route-map RMAP3 permit 10'],
                   None, None, None),
    CmdMapTestInfo('ROUTE_MAP', 'RMAP3|10',
                   {'set_ext_community_inline': ['none']},
                   conf_rm_cmd('RMAP3', 'permit', '10') + ['set extcommunity none'],
                   False,
                   conf_rm_cmd('RMAP3', 'permit', '10') + ['no set extcommunity none'],
                   None, ['bgpd']),
    # --- RMAP4: set large-community additive ---
    CmdMapTestInfo('ROUTE_MAP', 'RMAP4|10',
                   {'route_operation': 'permit'},
                   conf_rm_cmd('RMAP4', 'permit', '10'),
                   False, [conf_cmd, 'no route-map RMAP4 permit 10'],
                   None, None, None),
    CmdMapTestInfo('ROUTE_MAP', 'RMAP4|10',
                   {'set_large_community_inline': ['65000:1:1', '65000:2:2'],
                    'set_large_community_additive': 'true'},
                   conf_rm_cmd('RMAP4', 'permit', '10') + ['{}set large-community 65000:1:1 65000:2:2 additive'],
                   False,
                   conf_rm_cmd('RMAP4', 'permit', '10') + ['no set large-community 65000:1:1 65000:2:2'],
                   None, ['bgpd']),
    # --- RMAP5: match large-community and set large-community from a list ---
    CmdMapTestInfo('LARGE_COMMUNITY_SET', 'lc_ref',
                   {'set_type': 'STANDARD', 'match_action': 'ALL',
                    'community_member': ['65000:5:5', '65000:6:6']},
                   [conf_cmd, 'bgp large-community-list standard lc_ref permit 65000:5:5 65000:6:6'],
                   False,
                   [conf_cmd, 'no bgp large-community-list standard lc_ref']),
    CmdMapTestInfo('ROUTE_MAP', 'RMAP5|10',
                   {'route_operation': 'permit'},
                   conf_rm_cmd('RMAP5', 'permit', '10'),
                   False, [conf_cmd, 'no route-map RMAP5 permit 10'],
                   None, None, None),
    CmdMapTestInfo('ROUTE_MAP', 'RMAP5|10',
                   {'match_large_community': 'lc_ref'},
                   conf_rm_cmd('RMAP5', 'permit', '10') + ['{}match large-community lc_ref'],
                   False, None, None, ['bgpd']),
    CmdMapTestInfo('ROUTE_MAP', 'RMAP5|10',
                   {'set_large_community_ref': 'lc_ref'},
                   conf_rm_cmd('RMAP5', 'permit', '10') + ['{}set large-community 65000:5:5 65000:6:6'],
                   False, None, None, ['bgpd']),
]


def test_route_map_community():
    data_set_del_test(route_map_community_data)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def run_config_steps(steps, run_cmd):
    """Apply (table, key, row) CONFIG_DB states in order on one daemon.

    row is the whole row after the change, or None for a row delete. Returns
    the FRR commands (last '-c' argument) each step sent."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handlers = dict(daemon.table_handler_list)
    sent = []
    for table, key, row in steps:
        run_cmd.reset_mock()
        handlers[table](table, key, copy.deepcopy(row))
        sent.append([call[0][1][-1] for call in run_cmd.call_args_list])
    return sent


def rmap_row(**fields):
    return dict({'route_operation': 'permit'}, **fields)


@pytest.mark.parametrize('inline, additive, frr_cmd', [
    ('set_community_inline', 'set_community_additive', 'set community 5:6 10:20'),
    ('set_large_community_inline', 'set_large_community_additive', 'set large-community 5:6:7 10:20:30'),
])
def test_route_map_additive_flag_removed(inline, additive, frr_cmd):
    values = frr_cmd.split()[2:]
    sent = run_config_steps([
        ('ROUTE_MAP', 'RMAP|10', rmap_row(**{inline: values, additive: 'true'})),
        ('ROUTE_MAP', 'RMAP|10', rmap_row(**{inline: values})),
    ])
    assert sent[0][-1] == frr_cmd + ' additive'
    # Removing only the flag sets the same values again, now replacing
    assert sent[1] == [frr_cmd]


def test_route_map_none_ignores_additive():
    sent = run_config_steps([
        ('ROUTE_MAP', 'RMAP|10', rmap_row(set_community_inline=['none'],
                                          set_community_additive='true',
                                          set_large_community_inline=['none'],
                                          set_large_community_additive='true')),
    ])
    assert 'set community none' in sent[0]
    assert 'set large-community none' in sent[0]
    assert not any(cmd.endswith('additive') for cmd in sent[0])


def test_route_map_set_large_community_is_independent_of_set_community():
    sent = run_config_steps([
        ('ROUTE_MAP', 'RMAP|10', rmap_row(set_community_inline=['65000:100'],
                                          set_large_community_inline=['65000:1:1'],
                                          set_large_community_additive='true')),
    ])
    assert 'set community 65000:100' in sent[0]
    assert 'set large-community 65000:1:1 additive' in sent[0]


def test_route_map_extcommunity_none_clears_rt_and_soo():
    rt = rmap_row(set_ext_community_inline=['route-target:1:1'])
    sent = run_config_steps([
        ('ROUTE_MAP', 'RMAP|10', rt),
        ('ROUTE_MAP', 'RMAP|10', rmap_row(set_ext_community_inline=['none'])),
        ('ROUTE_MAP', 'RMAP|10', rt),
        ('ROUTE_MAP', 'RMAP|10', rmap_row(set_ext_community_inline=['none'])),
        ('ROUTE_MAP', 'RMAP|10', rmap_row()),
    ])
    assert sent[1] == ['no set extcommunity rt', 'no set extcommunity soo', 'set extcommunity none']
    assert sent[2] == ['no set extcommunity none', 'no set extcommunity rt',
                       'no set extcommunity soo', 'set extcommunity rt 1:1']
    assert sent[4] == ['no set extcommunity none']


@pytest.mark.parametrize('table, member, frr_list', [
    ('COMMUNITY_SET', '1:1', 'bgp community-list standard c1 {} 1:1'),
    ('EXTENDED_COMMUNITY_SET', 'route-target:1:1', 'bgp extcommunity-list standard c1 {} rt 1:1'),
    ('LARGE_COMMUNITY_SET', '1:1:1', 'bgp large-community-list standard c1 {} 1:1:1'),
])
def test_community_set_action_change_and_removal(table, member, frr_list):
    row = {'set_type': 'STANDARD', 'match_action': 'ANY', 'community_member': [member]}
    no_list = 'no ' + frr_list.split(' c1 ')[0] + ' c1'
    sent = run_config_steps([
        (table, 'c1', dict(row, action='permit')),
        (table, 'c1', dict(row, action='deny')),
        (table, 'c1', row),
        (table, 'c1', None),
    ])
    assert sent[0] == [frr_list.format('permit')]
    assert sent[1] == [no_list, frr_list.format('deny')]
    # Removing only action keeps the list in FRR with the default permit
    assert sent[2] == [no_list, frr_list.format('permit')]
    assert sent[3] == [no_list]


def bgpd_template_env():
    from jinja2 import Environment, FileSystemLoader
    import os

    template_dir = os.path.join(os.path.dirname(__file__), '..', 'templates', 'bgpd')
    return Environment(loader=FileSystemLoader(template_dir))


def rendered_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def test_route_map_template_communities():
    template = bgpd_template_env().get_template('bgpd.conf.db.route_map.j2')
    lines = rendered_lines(template.render(
        LARGE_COMMUNITY_SET={'lc1': {'set_type': 'STANDARD', 'match_action': 'ANY',
                                     'community_member': ['65000:5:5', '65000:6:6']}},
        ROUTE_MAP={
            ('RM1', '10'): {'route_operation': 'permit',
                            'match_large_community': 'lc1',
                            'set_community_inline': ['65000:100'],
                            'set_large_community_inline': ['65000:1:1'],
                            'set_large_community_additive': 'true',
                            'set_ext_community_inline': ['route-target:1:1', 'route-origin:2:2']},
            ('RM2', '10'): {'route_operation': 'permit',
                            'set_community_inline': ['none'],
                            'set_community_additive': 'true',
                            'set_ext_community_inline': ['none'],
                            'set_large_community_ref': 'lc1',
                            'set_large_community_additive': 'true'},
            ('RM3', '10'): {'route_operation': 'permit',
                            'set_community_inline': ['1:1'],
                            'set_community_additive': 'true',
                            'set_large_community_inline': ['none']},
        }))
    rm1 = lines[lines.index('route-map RM1 permit 10'):lines.index('route-map RM2 permit 10')]
    rm2 = lines[lines.index('route-map RM2 permit 10'):lines.index('route-map RM3 permit 10')]
    rm3 = lines[lines.index('route-map RM3 permit 10'):]
    assert 'match large-community lc1' in rm1
    assert 'set community 65000:100' in rm1
    assert 'set large-community 65000:1:1 additive' in rm1
    assert 'set extcommunity rt 1:1' in rm1
    assert 'set extcommunity soo 2:2' in rm1
    assert 'set community none' in rm2
    assert 'set extcommunity none' in rm2
    assert 'set large-community 65000:5:5 65000:6:6 additive' in rm2
    assert 'set community 1:1 additive' in rm3
    assert 'set large-community none' in rm3


def test_comm_list_template():
    template = bgpd_template_env().get_template('bgpd.conf.db.comm_list.j2')
    lines = rendered_lines(template.render(
        COMMUNITY_SET={'c1': {'set_type': 'STANDARD', 'match_action': 'ALL', 'action': 'deny',
                              'community_member': ['1:1', '2:2']}},
        EXTENDED_COMMUNITY_SET={'e1': {'set_type': 'STANDARD', 'match_action': 'ANY',
                                       'community_member': ['route-target:1:1']}},
        LARGE_COMMUNITY_SET={'l1': {'set_type': 'STANDARD', 'match_action': 'ANY', 'action': 'deny',
                                    'community_member': ['65000:1:1', '65000:1:2']},
                             'l2': {'set_type': 'EXPANDED', 'match_action': 'ALL', 'action': 'permit',
                                    'community_member': ['^65000:.*$']}}))
    assert 'bgp community-list standard c1 deny 1:1 2:2' in lines
    assert 'bgp extcommunity-list standard e1 permit rt 1:1' in lines
    assert 'bgp large-community-list standard l1 deny 65000:1:1' in lines
    assert 'bgp large-community-list standard l1 deny 65000:1:2' in lines
    assert 'bgp large-community-list expanded l2 permit ^65000:.*$' in lines

    # Large community lists alone still open the section
    lines = rendered_lines(template.render(LARGE_COMMUNITY_SET={'l1': {
        'set_type': 'STANDARD', 'match_action': 'ALL', 'community_member': ['1:2:3']}}))
    assert lines == ['!', 'bgp large-community-list standard l1 permit 1:2:3']
