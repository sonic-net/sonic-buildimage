import os

import jinja2
import pytest

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates', 'bgpd')


def render(aggregate_addr):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATE_DIR))
    out = env.get_template('bgpd.conf.db.addr_family.j2').render(vrf='default',
                                                                 BGP_GLOBALS_AF_AGGREGATE_ADDR=aggregate_addr)
    return [' '.join(line.split()) for line in out.splitlines() if line.strip().startswith('aggregate-address')]


# frrcfgd at runtime sends 'aggregate-address <prefix> as-set summary-only route-map <policy>'.
@pytest.mark.parametrize('fields, expected', [
    ({'as_set': 'true', 'summary_only': 'true', 'policy': 'RM_AGG'},
     'aggregate-address 10.10.0.0/16 as-set summary-only route-map RM_AGG'),
    ({'as_set': 'true', 'policy': 'RM_AGG'}, 'aggregate-address 10.10.0.0/16 as-set route-map RM_AGG'),
    ({'policy': 'RM_AGG'}, 'aggregate-address 10.10.0.0/16 route-map RM_AGG'),
    ({'summary_only': 'true'}, 'aggregate-address 10.10.0.0/16 summary-only'),
])
def test_aggregate_address_route_map(fields, expected):
    lines = render({('default', 'ipv4_unicast', '10.10.0.0/16'): fields})
    assert lines == [expected]
