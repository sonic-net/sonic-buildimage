import os

import jinja2
import pytest

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        '..', 'templates', 'bgpd', 'bgpd.conf.db.route_map.j2')


def render(**tables):
    with open(TEMPLATE) as f:
        template = jinja2.Template(f.read())
    out = template.render(**tables)
    return [line.strip() for line in out.splitlines() if line.strip() and line.strip() != '!']


def comm_set(members):
    return {'set_type': 'STANDARD', 'match_action': 'ANY', 'community_member': members}


# set_community_ref names a COMMUNITY_SET. frrcfgd at runtime sends the members of the set,
# FRR does not take a set name in 'set community'.
def test_set_community_ref():
    lines = render(ROUTE_MAP={('RM_OUT', '10'): {'route_operation': 'permit', 'set_community_ref': 'CS1'}},
                   COMMUNITY_SET={'CS1': comm_set(['65000:100', '65000:200'])})
    assert lines == ['route-map RM_OUT permit 10', 'set community 65000:100 65000:200']


# set_ext_community_ref names an EXTENDED_COMMUNITY_SET. frrcfgd at runtime sends the route-target
# members as 'set extcommunity rt' and the route-origin members as 'set extcommunity soo', and
# nothing when the set does not exist.
@pytest.mark.parametrize('ext_comm_set, expected', [
    ({'ECS1': comm_set(['route-target:65000:1', 'route-origin:65000:2'])},
     ['set extcommunity rt 65000:1', 'set extcommunity soo 65000:2']),
    ({'ECS1': comm_set(['route-origin:65000:2', 'route-origin:65000:3'])},
     ['set extcommunity soo 65000:2 65000:3']),
    ({}, []),
])
def test_set_ext_community_ref(ext_comm_set, expected):
    lines = render(ROUTE_MAP={('RM_OUT', '10'): {'route_operation': 'permit', 'set_ext_community_ref': 'ECS1'}},
                   EXTENDED_COMMUNITY_SET=ext_comm_set)
    assert lines == ['route-map RM_OUT permit 10'] + expected
