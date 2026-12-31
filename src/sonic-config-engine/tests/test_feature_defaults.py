"""Keep shipped FEATURE defaults compatible with sonic_py_common.feature_config.

Users of feature_config do not render FEATURE values as templates. They accept
literal values and the exact default strings recognized by feature_config.
"""

import itertools
import json
import os

import pytest
from jinja2 import Environment, FileSystemLoader, Template

from sonic_py_common import feature_config
from sonic_py_common.feature_config import FEATURE_FIELDS, resolve_feature_value, supports_feature_value

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..')
INCLUDE_FLAGS = (
    'include_p4rt', 'include_router_advertiser', 'include_lldp', 'include_snmp', 'include_teamd',
    'include_dhcp_server', 'include_iccpd', 'include_mgmt_framework', 'include_mux', 'include_nat',
    'include_restapi', 'include_sflow', 'include_macsec', 'include_system_gnmi', 'include_system_otel',
    'include_system_eventd', 'include_redfish', 'include_kubernetes',
)
INSTALLER_SERVICES = ' '.join((
    'bgp@.service', 'lldp.service', 'lldp@.service', 'snmp.service', 'swss@.service', 'teamd@.service',
    'macsec@.service', 'dhcp_relay.service', 'hft@.service', 'gnmi.service',
))
DEVICE_TYPES = (
    None, 'ToRRouter', 'LeafRouter', 'SpineRouter', 'UpperSpineRouter', 'LowerRegionalHub', 'BackEndToRRouter',
    'BackEndLeafRouter', 'EPMS', 'MgmtTsToR', 'MgmtToRRouter', 'BmcMgmtToRRouter',
)


def render_init_cfg(include, platform, reduce_image):
    context = dict.fromkeys(INCLUDE_FLAGS, include)
    context.update(sonic_asic_platform=platform, BUILD_REDUCE_IMAGE_SIZE=reduce_image,
                   installer_services=INSTALLER_SERVICES)
    environment = Environment(loader=FileSystemLoader(ROOT), extensions=['jinja2.ext.do'])
    return json.loads(environment.get_template('files/build_templates/init_cfg.json.j2').render(context))


def shipped_feature_values():
    for include, platform, reduce_image in itertools.product(
            ('y', 'n'), ('broadcom', 'mellanox', 'vs', 'nvidia-bluefield', 'aspeed'), ('y', 'n')):
        for feature, fields in render_init_cfg(include, platform, reduce_image)['FEATURE'].items():
            for field in FEATURE_FIELDS:
                if field in fields:
                    value = fields[field]
                    # Configuration loading stores JSON booleans as "True" or "False".
                    yield feature, field, str(value) if isinstance(value, bool) else value


def device_configs():
    for device_type, subtype, module, ports, macsec in itertools.product(
            DEVICE_TYPES, (None, 'DualToR', 'SmartSwitch'), (None, 'linecard', 'supervisor'),
            (True, False), (True, False)):
        localhost = {}
        if device_type:
            localhost['type'] = device_type
        if subtype:
            localhost['subtype'] = subtype
        runtime = {'ETHERNET_PORTS_PRESENT': ports, 'MACSEC_SUPPORTED': macsec}
        if module:
            runtime['CHASSIS_METADATA'] = {'module_type': module}
        yield {'DEVICE_METADATA': {'localhost': localhost}, 'DEVICE_RUNTIME_METADATA': runtime}


def render_like_previous_consumers(template, device_config):
    rendered = template.render(device_config)
    return {'true': 'True', 'false': 'False'}.get(rendered.lower(), rendered)


def test_every_shipped_feature_value_is_supported():
    templated = set()
    for feature, field, value in shipped_feature_values():
        assert supports_feature_value(feature, field, value), (feature, field, value)
        if '{%' in value:
            templated.add((feature, field))
    assert templated, 'init_cfg.json.j2 rendering produced no deferred FEATURE defaults'


@pytest.mark.parametrize('feature, field, value', sorted(
    (feature, field, value)
    for (feature, field), defaults in feature_config._LEGACY_DEFAULTS.items()
    for value in defaults
))
def test_recognized_defaults_match_previous_template_rendering(feature, field, value):
    template = Template(value)
    for device_config in device_configs():
        expected = render_like_previous_consumers(template, device_config)
        assert resolve_feature_value(feature, field, value, device_config) == expected, device_config


def test_macsec_default_without_support_metadata_matches_previous_rendering():
    device_config = {'DEVICE_METADATA': {'localhost': {'type': 'ToRRouter'}},
                     'DEVICE_RUNTIME_METADATA': {'ETHERNET_PORTS_PRESENT': True}}
    for value in feature_config._LEGACY_DEFAULTS[('macsec', 'state')]:
        assert resolve_feature_value('macsec', 'state', value, device_config) == 'disabled'
        assert render_like_previous_consumers(Template(value), device_config) == 'disabled'
