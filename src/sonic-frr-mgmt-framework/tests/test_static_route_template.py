import ipaddress
import os

import jinja2
import pytest

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates', 'staticd')


def render(static_route):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATE_DIR))
    env.filters['ipv4'] = lambda v: ipaddress.ip_address(v).version == 4
    out = env.get_template('staticd.db.conf.j2').render(STATIC_ROUTE=static_route)
    return [' '.join(line.split()) for line in out.splitlines() if line.strip() and not line.strip().startswith('!')]


# advertise and bfd take one value per route; frrcfgd at runtime installs every next hop of such a row.
@pytest.mark.parametrize('key, fields, expected', [
    (('Vrf_srlA', '198.51.101.0/24'),
     {'nexthop': '10.200.3.2,10.200.2.2', 'ifname': 'Ethernet12,Ethernet8', 'nexthop-vrf': 'default,Vrf_srlB',
      'advertise': 'false'},
     ['vrf Vrf_srlA',
      'ip route 198.51.101.0/24 10.200.3.2 Ethernet12 nexthop-vrf default',
      'ip route 198.51.101.0/24 10.200.2.2 Ethernet8 nexthop-vrf Vrf_srlB',
      'exit-vrf']),
    ('198.51.102.0/24',
     {'nexthop': '10.200.3.2,10.200.2.2', 'ifname': 'Ethernet12,Ethernet8', 'bfd': 'false'},
     ['ip route 198.51.102.0/24 10.200.3.2 Ethernet12',
      'ip route 198.51.102.0/24 10.200.2.2 Ethernet8']),
    ('198.51.104.0/24',
     {'nexthop': '10.200.3.2,10.200.2.2', 'ifname': 'Ethernet12', 'advertise': 'false'},
     []),
], ids=['advertise', 'bfd', 'nexthop_ifname_mismatch'])
def test_static_route_multi_nexthop_with_route_flag(key, fields, expected):
    assert render({key: fields}) == expected
