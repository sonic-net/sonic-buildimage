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


# CONFIG_DB values are strings, so set_repeat_asn must be compared as a number: '2' > 0 raises
# TypeError and no FRR startup configuration is generated at all. set_repeat_asn is optional, as
# in frrcfgd at runtime ('+set_repeat_asn', repeat count 1 when it is absent).
@pytest.mark.parametrize('fields, expected', [
    ({'set_asn': '65200', 'set_repeat_asn': '2'}, ['set as-path prepend 65200 65200']),
    ({'set_asn': '65200', 'set_repeat_asn': '1'}, ['set as-path prepend 65200']),
    ({'set_asn': '65200'}, ['set as-path prepend 65200']),
    ({'set_asn': '65200', 'set_repeat_asn': '0'}, []),
])
def test_set_as_path_prepend(fields, expected):
    fields = dict(fields, route_operation='permit')
    lines = render({('RM_OUT', '10'): fields})
    assert lines == ['route-map RM_OUT permit 10'] + expected
