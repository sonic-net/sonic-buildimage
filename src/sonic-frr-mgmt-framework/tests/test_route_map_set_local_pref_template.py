import os

import jinja2

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        '..', 'templates', 'bgpd', 'bgpd.conf.db.route_map.j2')


def render(route_map):
    with open(TEMPLATE) as f:
        template = jinja2.Template(f.read())
    out = template.render(ROUTE_MAP=route_map)
    return [line.strip() for line in out.splitlines() if line.strip() and line.strip() != '!']


# The sonic-route-map YANG leaf, and the field frrcfgd reads at runtime, is set_local_pref.
def test_set_local_preference():
    lines = render({('RM_IN', '10'): {'route_operation': 'permit', 'set_local_pref': '210'}})
    assert lines == ['route-map RM_IN permit 10', 'set local-preference 210']
