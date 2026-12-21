import os

import jinja2
import pytest

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates', 'bgpd')


def render(route_redistribute):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATE_DIR))
    out = env.get_template('bgpd.conf.db.addr_family.j2').render(vrf='default', ROUTE_REDISTRIBUTE=route_redistribute)
    return [line.strip() for line in out.splitlines() if line.strip().startswith('redistribute')]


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
