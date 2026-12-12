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


# set_asn_list is a comma separated string. frrcfgd at runtime sends it as
# 'set as-path prepend' with the ASNs separated by spaces.
@pytest.mark.parametrize('asn_list, expected', [
    ('65200', 'set as-path prepend 65200'),
    ('65200,65201,65202', 'set as-path prepend 65200 65201 65202'),
])
def test_set_as_path_prepend_asn_list(asn_list, expected):
    lines = render({('RM_OUT', '10'): {'route_operation': 'permit', 'set_asn_list': asn_list}})
    assert lines == ['route-map RM_OUT permit 10', expected]
