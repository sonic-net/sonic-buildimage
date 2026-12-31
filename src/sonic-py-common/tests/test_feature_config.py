import pytest

from sonic_py_common.feature_config import FEATURE_FIELDS, FeatureConfigError, resolve_feature_value, supports_feature_value


BGP_DEFAULT = (
    "{% if not DEVICE_RUNTIME_METADATA['ETHERNET_PORTS_PRESENT'] or "
    "('CHASSIS_METADATA' in DEVICE_RUNTIME_METADATA and "
    "DEVICE_RUNTIME_METADATA['CHASSIS_METADATA']['module_type'] in ['supervisor']) "
    "%}disabled{% else %}enabled{% endif %}"
)


@pytest.mark.parametrize("ports,module,expected", [
    (True, None, "enabled"),
    (True, "linecard", "enabled"),
    (True, "supervisor", "disabled"),
    (False, None, "disabled"),
])
def test_legacy_bgp_default(ports, module, expected):
    runtime = {"ETHERNET_PORTS_PRESENT": ports}
    if module:
        runtime["CHASSIS_METADATA"] = {"module_type": module}
    config = {"DEVICE_RUNTIME_METADATA": runtime}
    assert resolve_feature_value("bgp", "state", BGP_DEFAULT, config) == expected


def test_stock_default_is_only_recognized_for_its_intended_field():
    config = {"DEVICE_RUNTIME_METADATA": {"ETHERNET_PORTS_PRESENT": True}}
    with pytest.raises(FeatureConfigError, match=r"Invalid FEATURE\|swss field state"):
        resolve_feature_value("swss", "state", BGP_DEFAULT, config)
    with pytest.raises(FeatureConfigError, match=r"Invalid FEATURE\|bgp field delayed"):
        resolve_feature_value("bgp", "delayed", BGP_DEFAULT, config)


def test_legacy_default_waits_for_required_platform_metadata():
    with pytest.raises(FeatureConfigError, match=r"Platform metadata unavailable"):
        resolve_feature_value("bgp", "state", BGP_DEFAULT, {})


def test_configured_literals_override_platform_defaults():
    config = {"DEVICE_RUNTIME_METADATA": {"ETHERNET_PORTS_PRESENT": False}}
    assert resolve_feature_value("bgp", "state", "always_enabled", config) == "always_enabled"
    assert resolve_feature_value("lldp", "has_per_asic_scope", "tRuE", config) == "True"
    for field in FEATURE_FIELDS:
        with pytest.raises(FeatureConfigError, match=r"Invalid FEATURE\|bgp field " + field):
            resolve_feature_value("bgp", field, "invalid", config)


@pytest.mark.parametrize("field", FEATURE_FIELDS)
def test_template_payload_is_rejected_without_evaluation(field, tmp_path):
    marker = tmp_path / "evaluated"
    payload = "{{ self.__init__.__globals__.__builtins__.open(%r, 'w').write('x') }}" % str(marker)
    config = {"DEVICE_RUNTIME_METADATA": {"ETHERNET_PORTS_PRESENT": True}}
    for value in (payload, payload + "enabled", payload + "True", "{% if true %}enabled{% endif %}"):
        with pytest.raises(FeatureConfigError):
            resolve_feature_value("bgp", field, value, config)
    assert not marker.exists()


@pytest.mark.parametrize("role,expected", [
    ("ToRRouter", "enabled"),
    ("LeafRouter", "disabled"),
    ("BackEndLeafRouter", "disabled"),
    (None, "disabled"),
])
def test_legacy_restapi_default(role, expected):
    value = (
        "{% if (DEVICE_METADATA is defined and DEVICE_METADATA['localhost'] is defined and "
        "DEVICE_METADATA['localhost']['type'] is defined and DEVICE_METADATA['localhost']['type'] "
        "is not in ['LeafRouter', 'BackEndLeafRouter']) %}enabled{% else %}disabled{% endif %}"
    )
    metadata = {"type": role} if role is not None else {}
    config = {"DEVICE_METADATA": {"localhost": metadata}}
    assert resolve_feature_value("restapi", "state", value, config) == expected


def test_non_string_values_are_rejected_and_support_check_matches_resolution():
    for field in FEATURE_FIELDS:
        with pytest.raises(FeatureConfigError):
            resolve_feature_value("bgp", field, True, {})
    assert supports_feature_value("bgp", "state", BGP_DEFAULT)
    assert not supports_feature_value("swss", "state", BGP_DEFAULT)
    assert not supports_feature_value("bgp", "state", "{{ 7 * 7 }}enabled")
    assert not supports_feature_value("bgp", "state", None)
