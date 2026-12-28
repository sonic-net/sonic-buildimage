from unittest.mock import MagicMock, NonCallableMagicMock, patch

import pytest

swsscommon_module_mock = MagicMock(ConfigDBConnector=NonCallableMagicMock)
mockmapping = {'swsscommon.swsscommon': swsscommon_module_mock}

ND_PREFIX_TABLES = (
    ('INTERFACE_ND_PREFIX', 'Ethernet8'),
    ('PORTCHANNEL_INTERFACE_ND_PREFIX', 'PortChannel42'),
    ('VLAN_INTERFACE_ND_PREFIX', 'Vlan100'),
    ('VLAN_SUB_INTERFACE_ND_PREFIX', 'Ethernet12.10'),
    ('VLAN_SUB_INTERFACE_ND_PREFIX', 'Eth120.10'),
    ('VLAN_SUB_INTERFACE_ND_PREFIX', 'Po0003.10'),
)

ND_SCALAR_TABLES = (
    ('INTERFACE', 'Ethernet8'),
    ('PORTCHANNEL_INTERFACE', 'PortChannel42'),
    ('VLAN_INTERFACE', 'Vlan100'),
    ('VLAN_SUB_INTERFACE', 'Ethernet12.10'),
    ('VLAN_SUB_INTERFACE', 'Eth120.10'),
    ('VLAN_SUB_INTERFACE', 'Po0003.10'),
)


def _get_vtysh_commands(run_cmd_mock):
    """Return searchable vtysh config strings from all g_run_command calls."""
    out = []
    for mock_call in run_cmd_mock.call_args_list:
        cmd = mock_call[0][1]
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


def _nd_cmds(run_cmd_mock):
    return [c for c in _get_vtysh_commands(run_cmd_mock) if 'ipv6 nd ' in c]


def _nd_prefix_cmds(run_cmd_mock):
    return [c for c in _get_vtysh_commands(run_cmd_mock) if 'ipv6 nd prefix' in c]


def _table_handler(daemon, table):
    hdlrs = [h for t, h in daemon.table_handler_list if t == table]
    assert len(hdlrs) == 1
    return hdlrs[0]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('table,ifname', ND_PREFIX_TABLES)
def test_nd_prefix_keys_only_programs_defaults(run_cmd, table, ifname):
    """A keys-only row is valid YANG and must emit a bare ipv6 nd prefix command."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, table)
    key = '{}|2001:db8::/64'.format(ifname)

    hdlr(table, key, {})

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface {} ipv6 nd prefix 2001:db8::/64'.format(ifname)
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_null_placeholder_is_keys_only(run_cmd):
    """ConfigDB empty-hash placeholder NULL/NULL is still a keys-only advertise."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')

    hdlr('INTERFACE_ND_PREFIX', 'Ethernet8|2001:db8::/64', {'NULL': 'NULL'})

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd prefix 2001:db8::/64'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_no_advertise(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')

    hdlr('INTERFACE_ND_PREFIX', 'Ethernet8|2001:db8:b::/64',
         {'nd_prefix_no_advertise': 'true'})

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd prefix 2001:db8:b::/64 no-advertise'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('truthy', ['true', 'True', 'on', 'enabled', '1', True])
def test_nd_prefix_boolean_aliases(run_cmd, truthy):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')

    hdlr('INTERFACE_ND_PREFIX', 'Ethernet8|2001:db8:b::/64',
         {'nd_prefix_no_advertise': truthy})

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd prefix 2001:db8:b::/64 no-advertise'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_composite_command(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')

    hdlr('INTERFACE_ND_PREFIX', 'Ethernet8|2001:db8:a::/64', {
        'nd_prefix_valid_lifetime': '3600',
        'nd_prefix_preferred_lifetime': '1800',
        'nd_prefix_router_address': 'true',
        'nd_prefix_off_link': 'true',
        'disable_autoconfiguration': 'true',
    })

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 '
        'ipv6 nd prefix 2001:db8:a::/64 3600 1800 router-address off-link no-autoconfig'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_lifetimes_need_both(run_cmd):
    """A valid lifetime without a preferred one is not filled in from the valid value."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')

    hdlr('INTERFACE_ND_PREFIX', 'Ethernet8|2001:db8::/64',
         {'nd_prefix_valid_lifetime': '7200'})

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd prefix 2001:db8::/64'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_host_to_network(run_cmd):
    """Host addresses in the key must be programmed as the covering network."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')

    hdlr('INTERFACE_ND_PREFIX', 'Ethernet8|2001:db8:a::1/64',
         {'nd_prefix_valid_lifetime': '3600', 'nd_prefix_preferred_lifetime': '1800'})

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd prefix 2001:db8:a::/64 3600 1800'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_ipv4_skipped(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')

    hdlr('INTERFACE_ND_PREFIX', 'Ethernet8|10.0.0.1/24',
         {'nd_prefix_no_advertise': 'true'})

    assert _nd_prefix_cmds(run_cmd) == []
    run_cmd.assert_not_called()


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_invalid_ipv6_skipped(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')

    hdlr('INTERFACE_ND_PREFIX', 'Ethernet8|gggg::/64',
         {'nd_prefix_no_advertise': 'true'})

    assert _nd_prefix_cmds(run_cmd) == []
    run_cmd.assert_not_called()


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_full_delete(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')
    key = 'Ethernet8|2001:db8::/64'

    hdlr('INTERFACE_ND_PREFIX', key, {
        'nd_prefix_valid_lifetime': '3600',
        'nd_prefix_preferred_lifetime': '1800',
        'nd_prefix_off_link': 'true',
    })
    run_cmd.reset_mock()

    hdlr('INTERFACE_ND_PREFIX', key, None)

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 no ipv6 nd prefix 2001:db8::/64'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_keys_only_delete(run_cmd):
    """Deleting a keys-only row must still unprogram the prefix."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')
    key = 'Ethernet8|2001:db8::/64'

    hdlr('INTERFACE_ND_PREFIX', key, {})
    run_cmd.reset_mock()

    hdlr('INTERFACE_ND_PREFIX', key, None)

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 no ipv6 nd prefix 2001:db8::/64'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_add_field_sends_full_hash(run_cmd):
    """ConfigDB notifications are a full remaining hash, not a single-field delta."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')
    key = 'Ethernet8|2001:db8::/64'

    hdlr('INTERFACE_ND_PREFIX', key, {
        'nd_prefix_valid_lifetime': '3600',
        'nd_prefix_preferred_lifetime': '1800',
    })
    run_cmd.reset_mock()

    hdlr('INTERFACE_ND_PREFIX', key, {
        'nd_prefix_valid_lifetime': '3600',
        'nd_prefix_preferred_lifetime': '1800',
        'nd_prefix_off_link': 'true',
    })

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd prefix 2001:db8::/64 3600 1800 off-link'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_prefix_strip_attrs_keeps_advertise(run_cmd):
    """HDEL of the last optional attr leaves a keys-only row, which must stay programmed."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE_ND_PREFIX')
    key = 'Ethernet8|2001:db8::/64'

    hdlr('INTERFACE_ND_PREFIX', key, {'nd_prefix_valid_lifetime': '3600',
                                      'nd_prefix_preferred_lifetime': '1800'})
    run_cmd.reset_mock()

    hdlr('INTERFACE_ND_PREFIX', key, {})

    cmds = _nd_prefix_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd prefix 2001:db8::/64'
    ]
    assert all('no ipv6 nd prefix' not in c for c in cmds)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('table,ifname', ND_SCALAR_TABLES)
def test_nd_scalar_suppress_ra_false_enables_ra(run_cmd, table, ifname):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, table)

    hdlr(table, ifname, {'nd_suppress_ra': 'false'})

    assert _nd_cmds(run_cmd) == [
        'configure terminal interface {} no ipv6 nd suppress-ra'.format(ifname)
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('table,ifname', ND_SCALAR_TABLES)
def test_nd_scalar_suppress_ra_delete_restores_default(run_cmd, table, ifname):
    """YANG/FRR default is suppress-ra; HDEL must send the positive command."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, table)

    hdlr(table, ifname, {'nd_suppress_ra': 'false'})
    run_cmd.reset_mock()

    hdlr(table, ifname, {})

    assert _nd_cmds(run_cmd) == [
        'configure terminal interface {} ipv6 nd suppress-ra'.format(ifname)
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('truthy', ['true', 'True', 'on', 'enabled', '1', True])
def test_nd_scalar_boolean_true_aliases(run_cmd, truthy):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE')

    hdlr('INTERFACE', 'Ethernet8', {'nd_managed_config_flag': truthy})

    assert _nd_cmds(run_cmd) == [
        'configure terminal interface Ethernet8 ipv6 nd managed-config-flag'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('falsy', ['false', 'False', 'off', 'disabled', '0', False])
def test_nd_scalar_boolean_false_aliases(run_cmd, falsy):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE')

    hdlr('INTERFACE', 'Ethernet8', {'nd_other_config_flag': falsy})

    assert _nd_cmds(run_cmd) == [
        'configure terminal interface Ethernet8 no ipv6 nd other-config-flag'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_scalar_fast_retrans_false_and_delete_default(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE')

    hdlr('INTERFACE', 'Ethernet8', {'nd_ra_fast_retrans': 'false'})
    assert _nd_cmds(run_cmd) == [
        'configure terminal interface Ethernet8 no ipv6 nd ra-fast-retrans'
    ]
    run_cmd.reset_mock()

    hdlr('INTERFACE', 'Ethernet8', {})
    assert _nd_cmds(run_cmd) == [
        'configure terminal interface Ethernet8 ipv6 nd ra-fast-retrans'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_scalar_interval_and_msec(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE')

    hdlr('INTERFACE', 'Ethernet8', {'nd_ra_interval': '600'})
    assert _nd_cmds(run_cmd) == [
        'configure terminal interface Ethernet8 ipv6 nd ra-interval 600'
    ]
    run_cmd.reset_mock()

    # seconds → msec: SET the new form only; do not DESTROY after MODIFY
    hdlr('INTERFACE', 'Ethernet8', {'nd_ra_interval_msec': '1500'})
    cmds = _nd_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd ra-interval msec 1500'
    ]
    assert all('no ipv6 nd ra-interval' not in c for c in cmds)
    run_cmd.reset_mock()

    # msec → seconds: same rule in the other direction
    hdlr('INTERFACE', 'Ethernet8', {'nd_ra_interval': '30'})
    cmds = _nd_cmds(run_cmd)
    assert cmds == [
        'configure terminal interface Ethernet8 ipv6 nd ra-interval 30'
    ]
    assert all('no ipv6 nd ra-interval' not in c for c in cmds)
    run_cmd.reset_mock()

    hdlr('INTERFACE', 'Ethernet8', {})
    assert _nd_cmds(run_cmd) == [
        'configure terminal interface Ethernet8 no ipv6 nd ra-interval'
    ]


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_nd_scalar_extended_set(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'VLAN_INTERFACE')

    hdlr('VLAN_INTERFACE', 'Vlan100', {
        'nd_reachable_time': '3600000',
        'nd_ra_lifetime': '1800',
        'nd_ra_hop_limit': '64',
        'nd_adv_interval_option': 'true',
        'nd_suppress_ra': 'false',
    })

    text = ' '.join(_nd_cmds(run_cmd))
    assert 'ipv6 nd reachable-time 3600000' in text
    assert 'ipv6 nd ra-lifetime 1800' in text
    assert 'ipv6 nd ra-hop-limit 64' in text
    assert 'ipv6 nd adv-interval-option' in text
    assert 'no ipv6 nd suppress-ra' in text


class _FrrRaState:
    """Applies ra-interval/ra-lifetime commands one commit at a time and rejects
    any commit that breaks FRR's 'lifetime = 0 or lifetime * 1000 >= interval (ms)'."""

    def __init__(self):
        self.interval_ms = 600000
        self.lifetime = None
        self.rejected = []

    def __call__(self, table, cmd, *args, **kwargs):
        text = _get_vtysh_commands(MagicMock(call_args_list=[((table, cmd),)]))[0]
        interval_ms, lifetime = self.interval_ms, self.lifetime
        if 'no ipv6 nd ra-interval' in text:
            interval_ms = 600000
        elif 'ipv6 nd ra-interval msec ' in text:
            interval_ms = int(text.split()[-1])
        elif 'ipv6 nd ra-interval ' in text:
            interval_ms = int(text.split()[-1]) * 1000
        elif 'no ipv6 nd ra-lifetime' in text:
            lifetime = None
        elif 'ipv6 nd ra-lifetime ' in text:
            lifetime = int(text.split()[-1])
        if lifetime not in (None, 0) and lifetime * 1000 < interval_ms:
            self.rejected.append(text)
            return False
        self.interval_ms, self.lifetime = interval_ms, lifetime
        return True


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('before,after,interval_ms,lifetime', [
    # raise both: lifetime must go first
    ({'nd_ra_interval': '10', 'nd_ra_lifetime': '30'},
     {'nd_ra_interval': '100', 'nd_ra_lifetime': '200'}, 100000, 200),
    # lower both: interval must go first
    ({'nd_ra_interval': '100', 'nd_ra_lifetime': '200'},
     {'nd_ra_interval': '10', 'nd_ra_lifetime': '30'}, 10000, 30),
    # lifetime 0 with a larger interval
    ({'nd_ra_interval': '10', 'nd_ra_lifetime': '30'},
     {'nd_ra_interval': '100', 'nd_ra_lifetime': '0'}, 100000, 0),
    # msec interval, raise both
    ({'nd_ra_interval_msec': '4000', 'nd_ra_lifetime': '5'},
     {'nd_ra_interval_msec': '20000', 'nd_ra_lifetime': '30'}, 20000, 30),
    # seconds to msec, lower both
    ({'nd_ra_interval': '100', 'nd_ra_lifetime': '200'},
     {'nd_ra_interval_msec': '4000', 'nd_ra_lifetime': '5'}, 4000, 5),
    # remove the lifetime and raise the interval
    ({'nd_ra_interval': '10', 'nd_ra_lifetime': '30'},
     {'nd_ra_interval': '100'}, 100000, None),
    # remove the interval (600 s default) and raise the lifetime
    ({'nd_ra_interval': '10', 'nd_ra_lifetime': '30'},
     {'nd_ra_lifetime': '900'}, 600000, 900),
])
def test_nd_ra_interval_lifetime_order(run_cmd, before, after, interval_ms, lifetime):
    """Each vtysh command is its own FRR commit, so every step must pass FRR's
    lifetime-vs-interval check, whichever direction the values move."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    frr = _FrrRaState()
    run_cmd.side_effect = frr
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, 'INTERFACE')

    hdlr('INTERFACE', 'Ethernet8', dict(before))
    hdlr('INTERFACE', 'Ethernet8', dict(after))

    assert frr.rejected == []
    assert (frr.interval_ms, frr.lifetime) == (interval_ms, lifetime)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('row,interval_ms,lifetime', [
    ({'nd_ra_interval': '10', 'nd_ra_lifetime': '20'}, 10000, 20),
    ({'nd_ra_interval_msec': '4000', 'nd_ra_lifetime': '5'}, 4000, 5),
    ({'nd_ra_interval': '1000', 'nd_ra_lifetime': '3000'}, 1000000, 3000),
])
def test_nd_ra_interval_lifetime_order_on_replay(run_cmd, row, interval_ms, lifetime):
    """Startup replay (unified, use_template_render_for_restore false) starts with
    the cache already holding the row while FRR is at its defaults."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    frr = _FrrRaState()
    run_cmd.side_effect = frr
    daemon = BGPConfigDaemon()
    daemon.config_db.serialize_key.side_effect = lambda key: key
    daemon.table_data_cache = {'INTERFACE&&Ethernet8': dict(row)}

    daemon._BGPConfigDaemon__replay_table_entry('INTERFACE', 'Ethernet8', dict(row))

    assert frr.rejected == []
    assert (frr.interval_ms, frr.lifetime) == (interval_ms, lifetime)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
@pytest.mark.parametrize('table,key', [
    ('INTERFACE', 'Ethernet8|2001:db8::1/64'),
    ('VLAN_SUB_INTERFACE', 'Ethernet12.10|fc00::1:71/126'),
    ('VLAN_SUB_INTERFACE', 'Eth120.10|fc00::1:79/126'),
])
def test_nd_scalar_skips_interface_ip_prefix_key(run_cmd, table, key):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    hdlr = _table_handler(daemon, table)

    hdlr(table, key, {'nd_suppress_ra': 'false'})

    assert _nd_cmds(run_cmd) == []
    run_cmd.assert_not_called()
