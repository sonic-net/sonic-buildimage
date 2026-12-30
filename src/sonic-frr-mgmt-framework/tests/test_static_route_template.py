import os

import jinja2
import pytest

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates', 'staticd')


def render(static_route):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATE_DIR))
    env.filters['ipv4'] = lambda addr: ':' not in addr
    out = env.get_template('staticd.db.conf.j2').render(STATIC_ROUTE=static_route)
    return [line.strip() for line in out.splitlines() if line.strip().startswith('ip route')]


@pytest.mark.parametrize('field', ['advertise', 'bfd'])
def test_multiple_nexthops_with_per_route_field(field):
    lines = render({'10.10.0.0/16': {'nexthop': '10.0.0.1,10.0.0.2', 'ifname': 'Ethernet0,Ethernet4',
                                     field: 'false'}})
    assert lines == ['ip route 10.10.0.0/16 10.0.0.1 Ethernet0', 'ip route 10.10.0.0/16 10.0.0.2 Ethernet4']
