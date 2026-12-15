"""BGP SRv6 L3VPN export: SRv6 locator, explicit per-VRF SID and encapsulation-srv6."""
import os
import re
from unittest.mock import MagicMock, NonCallableMagicMock, patch

from jinja2 import Environment, FileSystemLoader


def mock_is_vrf_name_valid(name):
    return (isinstance(name, str) and name not in ('.', '..') and
            re.fullmatch(r'[A-Za-z0-9_.][A-Za-z0-9_.-]{0,14}', name) is not None)


def mock_is_interface_name_valid(name):
    return isinstance(name, str) and 0 < len(name) < 16


swsscommon_module_mock = MagicMock(
    ConfigDBConnector=NonCallableMagicMock,
    isInterfaceNameValid=mock_is_interface_name_valid,
    isVrfNameValid=mock_is_vrf_name_valid)
mockmapping = {'swsscommon.swsscommon': swsscommon_module_mock}

VRF = 'Vrf1'
ASN = '65100'
LOCATOR = 'loc1'
SID = 'fcbb:bbbb:1:46::'
PEER = '20.0.0.1'


def vtysh_lines(run_cmd):
    """The -c arguments of every vtysh command sent through g_run_command."""
    lines = []
    for call in run_cmd.call_args_list:
        cmd = call.args[1]
        lines += [cmd[idx + 1] for idx in range(len(cmd) - 1) if cmd[idx] == '-c']
    return lines


def handlers():
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    return daemon, dict(daemon.table_handler_list)


def render(config):
    template_dir = os.path.join(os.path.dirname(__file__), '..', 'templates', 'bgpd')
    env = Environment(loader=FileSystemLoader(template_dir), trim_blocks=True)
    env.filters['ipv4'] = lambda v: False
    env.filters['ipv6'] = lambda v: False
    return env.get_template('bgpd.conf.db.j2').render(**config)


def stanza(rendered, header):
    lines = [ln.strip() for ln in rendered.splitlines()]
    start = lines.index(header)
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        if lines[idx].startswith('router bgp'):
            end = idx
            break
    return lines[start:end]


def test_boot_template_renders_locator_sid_and_vpn_neighbor():
    rendered = render({
        'BGP_GLOBALS': {
            VRF: {
                'local_asn': ASN,
                'srv6_locator': LOCATOR,
                'sid_vpn_per_vrf_export_explicit': SID,
            },
            'default': {'local_asn': ASN},
        },
        'ROUTE_REDISTRIBUTE': {
            ('default', 'static', 'bgp', 'ipv4'): {},
        },
        'BGP_NEIGHBOR': {('default', PEER): {'asn': '65200'}},
        'BGP_NEIGHBOR_AF': {
            ('default', PEER, 'ipv4_vpn'): {
                'admin_status': 'true',
                'encapsulation_srv6': 'true',
                'send_default_route': 'true',
                'cap_orf': 'both',
            },
            ('default', PEER, 'ipv4_unicast'): {'admin_status': 'true'},
        },
    })
    lines = [ln.strip() for ln in rendered.splitlines()]
    # Vrf1 is first in the dict. The default instance is still rendered
    # first, because a VRF locator before it aborts bgpd.
    assert lines.index('router bgp {}'.format(ASN)) < lines.index('router bgp {} vrf {}'.format(ASN, VRF))

    vrf = stanza(rendered, 'router bgp {} vrf {}'.format(ASN, VRF))
    assert 'segment-routing srv6' in vrf
    assert 'locator {}'.format(LOCATOR) in vrf
    # The SID is a router-bgp command, after the srv6 node is closed.
    assert vrf.index('exit') < vrf.index('sid vpn per-vrf export explicit {}'.format(SID))

    default = stanza(rendered, 'router bgp {}'.format(ASN))
    vpn_at = default.index('address-family ipv4 vpn')
    uni_at = default.index('address-family ipv4 unicast')
    vpn_body = default[vpn_at:default.index('exit-address-family', vpn_at)]
    uni_body = default[uni_at:default.index('exit-address-family', uni_at)]
    assert 'neighbor {} activate'.format(PEER) in vpn_body
    assert 'neighbor {} encapsulation-srv6'.format(PEER) in vpn_body
    assert not any('default-originate' in ln or 'capability orf' in ln for ln in vpn_body)
    assert not any(ln.startswith('redistribute') for ln in vpn_body)
    assert 'redistribute static' in uni_body
    assert not any('encapsulation-srv6' in ln for ln in uni_body)


def test_boot_template_without_vpn_rows_has_no_vpn_family():
    rendered = render({
        'BGP_GLOBALS': {'default': {'local_asn': ASN}},
        'BGP_NEIGHBOR_AF': {('default', PEER, 'ipv4_unicast'): {'admin_status': 'true'}},
    })
    assert 'address-family ipv4 vpn' not in rendered
    assert 'address-family ipv6 vpn' not in rendered
    assert 'segment-routing srv6' not in rendered


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_locator_set_delete_and_rename(run_cmd):
    _, hdlr = handlers()
    glb = hdlr['BGP_GLOBALS']
    glb('BGP_GLOBALS', 'default', {'local_asn': ASN})
    run_cmd.reset_mock()
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': LOCATOR,
                             'sid_vpn_per_vrf_export_explicit': SID})
    lines = vtysh_lines(run_cmd)
    assert 'locator {}'.format(LOCATOR) in lines
    assert 'sid vpn per-vrf export explicit {}'.format(SID) in lines

    run_cmd.reset_mock()
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'sid_vpn_per_vrf_export_explicit': SID})
    lines = vtysh_lines(run_cmd)
    assert 'no locator {}'.format(LOCATOR) in lines
    assert 'locator {}'.format(LOCATOR) not in lines

    run_cmd.reset_mock()
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': 'loc2',
                             'sid_vpn_per_vrf_export_explicit': SID})
    assert 'locator loc2' in vtysh_lines(run_cmd)

    run_cmd.reset_mock()
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': LOCATOR,
                             'sid_vpn_per_vrf_export_explicit': SID})
    lines = vtysh_lines(run_cmd)
    assert lines.index('no locator loc2') < lines.index('locator {}'.format(LOCATOR))

    # An unchanged locator is not sent again: bgpd withdraws the instance's
    # SRv6 SIDs on every `locator` command.
    run_cmd.reset_mock()
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'router_id': '192.0.2.1',
                             'srv6_locator': LOCATOR,
                             'sid_vpn_per_vrf_export_explicit': SID})
    lines = vtysh_lines(run_cmd)
    assert 'bgp router-id 192.0.2.1' in lines
    assert not any(ln == 'locator {}'.format(LOCATOR) or ln.startswith('no locator') for ln in lines)

    run_cmd.reset_mock()
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'router_id': '192.0.2.1',
                             'srv6_locator': LOCATOR})
    assert 'no sid vpn per-vrf export explicit {}'.format(SID) in vtysh_lines(run_cmd)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_locator_waits_for_default_instance(run_cmd):
    daemon, hdlr = handlers()
    glb = hdlr['BGP_GLOBALS']
    # CONFIG_DB can already name the default ASN. That is not an instance
    # bgpd has, so the locator still waits.
    daemon.bgp_asn['default'] = ASN
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': LOCATOR,
                             'sid_vpn_per_vrf_export_explicit': SID})
    lines = vtysh_lines(run_cmd)
    assert 'locator {}'.format(LOCATOR) not in lines
    assert 'sid vpn per-vrf export explicit {}'.format(SID) in lines

    run_cmd.reset_mock()
    del daemon.bgp_asn['default']
    glb('BGP_GLOBALS', 'default', {'local_asn': ASN})
    lines = vtysh_lines(run_cmd)
    assert 'router bgp {} vrf default'.format(ASN) in lines
    assert 'locator {}'.format(LOCATOR) in lines
    assert lines.index('router bgp {} vrf default'.format(ASN)) < lines.index('locator {}'.format(LOCATOR))


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_rendered_instances_are_not_waited_for(run_cmd):
    from frrcfgd.frrcfgd import ExtConfigDBConnector
    rows = {'default': {'local_asn': ASN}, VRF: {'local_asn': ASN}}
    with patch.object(ExtConfigDBConnector, 'get_table', create=True,
                      side_effect=lambda table: dict(rows) if table == 'BGP_GLOBALS' else {}):
        daemon, hdlr = handlers()
    # Without a replay, frr.conf was rendered from CONFIG_DB, so the default
    # instance already exists and a VRF locator is sent at once.
    assert daemon._bgp_instance_created == {'default', VRF}
    run_cmd.reset_mock()
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': LOCATOR})
    assert 'locator {}'.format(LOCATOR) in vtysh_lines(run_cmd)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_dropped_deferred_locator_is_not_replayed(run_cmd):
    daemon, hdlr = handlers()
    glb = hdlr['BGP_GLOBALS']
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': LOCATOR})
    assert daemon._deferred_srv6_locators.get(VRF) == LOCATOR
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN})
    assert VRF not in daemon._deferred_srv6_locators
    run_cmd.reset_mock()
    glb('BGP_GLOBALS', 'default', {'local_asn': ASN})
    assert 'locator {}'.format(LOCATOR) not in vtysh_lines(run_cmd)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_deleted_vrf_drops_its_deferred_locator(run_cmd):
    daemon, hdlr = handlers()
    glb = hdlr['BGP_GLOBALS']
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': LOCATOR})
    glb('BGP_GLOBALS', VRF, None)
    assert VRF not in daemon._deferred_srv6_locators
    run_cmd.reset_mock()
    glb('BGP_GLOBALS', 'default', {'local_asn': ASN})
    assert 'locator {}'.format(LOCATOR) not in vtysh_lines(run_cmd)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_replay_does_not_resend_a_locator_bgpd_already_has(run_cmd):
    daemon, hdlr = handlers()
    glb = hdlr['BGP_GLOBALS']
    daemon._replaying = True
    daemon._running_srv6_locators = {'default': LOCATOR, VRF: LOCATOR}
    glb('BGP_GLOBALS', 'default', {'local_asn': ASN})
    run_cmd.reset_mock()
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': LOCATOR})
    assert not any(ln == 'locator {}'.format(LOCATOR) or ln.startswith('no locator')
                   for ln in vtysh_lines(run_cmd))
    daemon._replaying = False
    run_cmd.reset_mock()
    glb('BGP_GLOBALS', VRF, {'local_asn': ASN, 'srv6_locator': 'loc2'})
    lines = vtysh_lines(run_cmd)
    assert lines.index('no locator {}'.format(LOCATOR)) < lines.index('locator loc2')


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_replay_creates_the_default_instance_first(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    rows = {VRF: {'local_asn': ASN, 'srv6_locator': LOCATOR}, 'default': {'local_asn': ASN}}
    metadata = {'docker_routing_config_mode': 'unified', 'use_template_render_for_restore': 'false'}
    with patch.object(ExtConfigDBConnector, 'get_table', create=True,
                      side_effect=lambda table: dict(rows) if table == 'BGP_GLOBALS' else {}), \
            patch.object(ExtConfigDBConnector, 'get_entry', create=True,
                         side_effect=lambda table, key: dict(metadata) if table == 'DEVICE_METADATA' else {}), \
            patch.object(ExtConfigDBConnector, 'serialize_key', create=True, side_effect=lambda key: key), \
            patch.object(BGPConfigDaemon, '_BGPConfigDaemon__load_running_srv6_locators'):
        BGPConfigDaemon()
    lines = vtysh_lines(run_cmd)
    assert lines.index('router bgp {} vrf default'.format(ASN)) < lines.index('router bgp {} vrf {}'.format(ASN, VRF))
    assert 'locator {}'.format(LOCATOR) in lines


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_explicit_sid_replace_withdraws_the_old_sid(run_cmd):
    _, hdlr = handlers()
    glb = hdlr['BGP_GLOBALS']
    glb('BGP_GLOBALS', 'default', {'local_asn': ASN, 'sid_vpn_per_vrf_export_explicit': SID})
    run_cmd.reset_mock()
    glb('BGP_GLOBALS', 'default', {'local_asn': ASN, 'sid_vpn_per_vrf_export_explicit': 'fcbb:bbbb:1:47::'})
    lines = vtysh_lines(run_cmd)
    assert lines.index('no sid vpn per-vrf export explicit {}'.format(SID)) < lines.index(
        'sid vpn per-vrf export explicit fcbb:bbbb:1:47::')


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_encapsulation_srv6_only_on_vpn_family(run_cmd):
    _, hdlr = handlers()
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': ASN})
    hdlr['BGP_NEIGHBOR']('BGP_NEIGHBOR', 'default|{}'.format(PEER), {'asn': '65200'})
    nbr_af = hdlr['BGP_NEIGHBOR_AF']

    run_cmd.reset_mock()
    nbr_af('BGP_NEIGHBOR_AF', 'default|{}|ipv4_vpn'.format(PEER),
           {'admin_status': 'true', 'encapsulation_srv6': 'true'})
    lines = vtysh_lines(run_cmd)
    assert 'address-family ipv4 vpn' in lines
    assert 'neighbor {} encapsulation-srv6'.format(PEER) in lines

    run_cmd.reset_mock()
    nbr_af('BGP_NEIGHBOR_AF', 'default|{}|ipv4_unicast'.format(PEER),
           {'admin_status': 'true', 'encapsulation_srv6': 'true'})
    lines = vtysh_lines(run_cmd)
    assert 'address-family ipv4 unicast' in lines
    assert 'neighbor {} encapsulation-srv6'.format(PEER) not in lines

    run_cmd.reset_mock()
    nbr_af('BGP_NEIGHBOR_AF', 'default|{}|ipv4_vpn'.format(PEER),
           {'admin_status': 'true', 'encapsulation_srv6': 'false',
            'send_default_route': 'true', 'cap_orf': 'both'})
    lines = vtysh_lines(run_cmd)
    assert 'no neighbor {} encapsulation-srv6'.format(PEER) in lines
    assert not any('default-originate' in ln or 'capability orf' in ln for ln in lines)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_peer_group_encapsulation_srv6(run_cmd):
    _, hdlr = handlers()
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': ASN})
    run_cmd.reset_mock()
    hdlr['BGP_PEER_GROUP_AF']('BGP_PEER_GROUP_AF', 'default|PG_VPN|ipv6_vpn',
                              {'admin_status': 'true', 'encapsulation_srv6': 'true'})
    lines = vtysh_lines(run_cmd)
    assert 'address-family ipv6 vpn' in lines
    assert 'neighbor PG_VPN encapsulation-srv6' in lines


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_global_af_vpn_row_is_skipped(run_cmd):
    _, hdlr = handlers()
    hdlr['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': ASN})
    run_cmd.reset_mock()
    hdlr['BGP_GLOBALS_AF']('BGP_GLOBALS_AF', 'default|ipv4_vpn', {'max_ebgp_paths': '2'})
    assert not any(ln.startswith('address-family ipv4 vpn') for ln in vtysh_lines(run_cmd))
