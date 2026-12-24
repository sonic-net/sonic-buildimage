import os

import jinja2
import pytest

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates', 'bgpd')


def render_by_af(route_redistribute, vrf='default'):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATE_DIR))
    out = env.get_template('bgpd.conf.db.addr_family.j2').render(vrf=vrf, ROUTE_REDISTRIBUTE=route_redistribute)
    lines, af = [], None
    for line in (line.strip() for line in out.splitlines()):
        if line.startswith('address-family'):
            af = line
        elif line.startswith('redistribute'):
            lines.append((af, line))
    return lines


def render(route_redistribute):
    return [line for _, line in render_by_af(route_redistribute)]


# frrcfgd at runtime sends 'redistribute <protocol> metric <metric> route-map <route_map>'.
@pytest.mark.parametrize('fields, expected', [
    ({'metric': '50', 'route_map': ['RM_STATIC']}, 'redistribute static metric 50 route-map RM_STATIC'),
    ({'metric': '50'}, 'redistribute static metric 50'),
    ({'route_map': ['RM_STATIC']}, 'redistribute static route-map RM_STATIC'),
    ({}, 'redistribute static'),
])
def test_redistribute_metric(fields, expected):
    lines = render({('default', 'static', 'bgp', 'ipv4'): fields})
    assert lines == [expected]


# The CONFIG_DB name of OSPFv3 is ospf3, the FRR name is ospf6. frrcfgd at runtime sends
# 'redistribute ospf6' for an ipv6 ospf3 row and the other protocol names as they are.
@pytest.mark.parametrize('fields, expected', [
    ({}, 'redistribute ospf6'),
    ({'metric': '20'}, 'redistribute ospf6 metric 20'),
    ({'route_map': ['RM_OSPF6']}, 'redistribute ospf6 route-map RM_OSPF6'),
    ({'metric': '20', 'route_map': ['RM_OSPF6']}, 'redistribute ospf6 metric 20 route-map RM_OSPF6'),
])
def test_redistribute_ospf3_ipv6(fields, expected):
    lines = render_by_af({('default', 'ospf3', 'bgp', 'ipv6'): fields})
    assert lines == [('address-family ipv6 unicast', expected)]


# frrcfgd maps ospf3 only for ipv6, so an ipv4 ospf3 row renders as it is, the same as at runtime.
@pytest.mark.parametrize('protocol, af, expected', [
    ('ospf', 'ipv4', ('address-family ipv4 unicast', 'redistribute ospf')),
    ('ospf3', 'ipv4', ('address-family ipv4 unicast', 'redistribute ospf3')),
    ('static', 'ipv6', ('address-family ipv6 unicast', 'redistribute static')),
    ('connected', 'ipv6', ('address-family ipv6 unicast', 'redistribute connected')),
])
def test_redistribute_protocol_name(protocol, af, expected):
    assert render_by_af({('default', protocol, 'bgp', af): {}}) == [expected]


def test_redistribute_ospf_both_af():
    rows = {('default', 'ospf3', 'bgp', 'ipv6'): {},
            ('default', 'ospf', 'bgp', 'ipv4'): {}}
    assert render_by_af(rows) == [('address-family ipv4 unicast', 'redistribute ospf'),
                                  ('address-family ipv6 unicast', 'redistribute ospf6')]


@pytest.mark.parametrize('vrf, metric', [('default', '10'), ('Vrf_red', '30')])
def test_redistribute_ospf3_ipv6_vrf(vrf, metric):
    rows = {('default', 'ospf3', 'bgp', 'ipv6'): {'metric': '10'},
            ('Vrf_red', 'ospf3', 'bgp', 'ipv6'): {'metric': '30'}}
    assert render_by_af(rows, vrf) == [('address-family ipv6 unicast', 'redistribute ospf6 metric ' + metric)]
