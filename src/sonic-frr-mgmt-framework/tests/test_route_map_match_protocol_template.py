import os

import jinja2
import pytest

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        '..', 'templates', 'bgpd', 'bgpd.conf.db.route_map.j2')


def render(route_map):
    with open(TEMPLATE) as f:
        template = jinja2.Template(f.read())
    out = template.render(ROUTE_MAP=route_map)
    return [line.strip() for line in out.splitlines() if line.strip() and line.strip() != '!']


# The sonic-route-map YANG lists bgp, connected, ospf, ospf3 and static for match_protocol.
# FRR names OSPFv3 ospf6: frrcfgd at runtime sends 'match source-protocol ospf6' for ospf3
# ('src-proto' format) and the other names as they are.
@pytest.mark.parametrize('protocol, expected', [
    ('ospf3', 'match source-protocol ospf6'),
    ('ospf', 'match source-protocol ospf'),
    ('bgp', 'match source-protocol bgp'),
    ('connected', 'match source-protocol connected'),
    ('static', 'match source-protocol static'),
])
def test_match_protocol(protocol, expected):
    lines = render({('RM_IN', '10'): {'route_operation': 'permit', 'match_protocol': protocol}})
    assert lines == ['route-map RM_IN permit 10', expected]
