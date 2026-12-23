"""Resolve literal FEATURE settings and known defaults from older configs."""

FEATURE_STATES = ("enabled", "disabled", "always_enabled", "always_disabled")
_BOOLEAN_FIELDS = ("delayed", "has_global_scope", "has_per_asic_scope")
FEATURE_FIELDS = ("state",) + _BOOLEAN_FIELDS
_PORTS = "DEVICE_RUNTIME_METADATA['ETHERNET_PORTS_PRESENT']"
_SUPERVISOR = (
    "('CHASSIS_METADATA' in DEVICE_RUNTIME_METADATA and "
    "DEVICE_RUNTIME_METADATA['CHASSIS_METADATA']['module_type'] in ['supervisor'])"
)
_TYPE = "DEVICE_METADATA['localhost']['type']"
_TOR_ROLES = ("ToRRouter", "EPMS", "MgmtTsToR", "MgmtToRRouter", "BmcMgmtToRRouter")
_MACSEC_ROLES = ("SpineRouter", "UpperSpineRouter", "LowerRegionalHub")


class FeatureConfigError(ValueError):
    """A FEATURE field is invalid or its built-in default cannot be resolved."""


def _legacy_if(condition, yes, no):
    return "{% if " + condition + " %}" + yes + "{% else %}" + no + "{% endif %}"


def _has_ports(runtime):
    return runtime["ETHERNET_PORTS_PRESENT"]


def _module_is(runtime, module):
    return runtime.get("CHASSIS_METADATA", {}).get("module_type") == module


def _use_asic_services(runtime):
    return _has_ports(runtime) and not _module_is(runtime, "supervisor")


def _legacy_role_condition(comparison):
    return (
        "(DEVICE_METADATA is defined and DEVICE_METADATA['localhost'] is defined and "
        + _TYPE + " is defined and " + _TYPE + " " + comparison + ")"
    )


# The string keys are data identifiers for shipped defaults, never executable code.
# Exact (feature, field, value) matching also covers known values in saved configurations.
_LEGACY_DEFAULTS = {
    ("bgp", "state"): {
        _legacy_if("not " + _PORTS + " or " + _SUPERVISOR, "disabled", "enabled"):
            lambda local, runtime: "enabled" if _use_asic_services(runtime) else "disabled",
    },
    ("teamd", "state"): {
        _legacy_if("not " + _PORTS, "disabled", "enabled"):
            lambda local, runtime: "enabled" if _has_ports(runtime) else "disabled",
    },
    ("dhcp_relay", "state"): {
        _legacy_if("not " + _legacy_role_condition("is not in " + repr(list(_TOR_ROLES))), "enabled", "disabled"):
            lambda local, runtime: "enabled" if "type" not in local or local["type"] in _TOR_ROLES else "disabled",
        _legacy_if("not " + _legacy_role_condition("!= 'ToRRouter'"), "enabled", "disabled"):
            lambda local, runtime: "enabled" if local.get("type", "ToRRouter") == "ToRRouter" else "disabled",
    },
    ("mux", "state"): {
        _legacy_if("'subtype' in DEVICE_METADATA['localhost'] and DEVICE_METADATA['localhost']['subtype'] == 'DualToR'",
                   "enabled", "always_disabled"):
            lambda local, runtime: "enabled" if local.get("subtype") == "DualToR" else "always_disabled",
    },
    ("restapi", "state"): {
        _legacy_if(_legacy_role_condition("is not in ['LeafRouter', 'BackEndLeafRouter']"), "enabled", "disabled"):
            lambda local, runtime: "enabled"
            if "type" in local and local["type"] not in ("LeafRouter", "BackEndLeafRouter") else "disabled",
    },
    ("macsec", "state"): {
        _legacy_if("'type' in DEVICE_METADATA['localhost'] and " + _TYPE + " in " + repr(list(_MACSEC_ROLES))
                   + " and DEVICE_RUNTIME_METADATA['MACSEC_SUPPORTED']", "enabled", "disabled"):
            lambda local, runtime: "enabled"
            if local.get("type") in _MACSEC_ROLES and runtime["MACSEC_SUPPORTED"] else "disabled",
        _legacy_if("'type' in DEVICE_METADATA['localhost'] and " + _TYPE + " == 'SpineRouter'"
                   " and DEVICE_RUNTIME_METADATA['MACSEC_SUPPORTED']", "enabled", "disabled"):
            lambda local, runtime: "enabled"
            if local.get("type") == "SpineRouter" and runtime["MACSEC_SUPPORTED"] else "disabled",
    },
    ("pmon", "delayed"): {
        _legacy_if("'type' in DEVICE_METADATA['localhost'] and " + _TYPE + " == 'SpineRouter'", "False", "True"):
            lambda local, runtime: str(local.get("type") != "SpineRouter"),
    },
    ("lldp", "has_global_scope"): {
        _legacy_if("('CHASSIS_METADATA' in DEVICE_RUNTIME_METADATA and "
                   "DEVICE_RUNTIME_METADATA['CHASSIS_METADATA']['module_type'] in ['linecard'])", "False", "True"):
            lambda local, runtime: str(not _module_is(runtime, "linecard")),
    },
    ("lldp", "has_per_asic_scope"): {
        _legacy_if("not " + _PORTS + " or " + _SUPERVISOR, "False", "True"):
            lambda local, runtime: str(_use_asic_services(runtime)),
    },
}


def _literal_value(field, value):
    if isinstance(value, str):
        if field == "state" and value in FEATURE_STATES:
            return value
        if field in _BOOLEAN_FIELDS and value.lower() in ("true", "false"):
            return value.capitalize()
    return None


def _legacy_resolver(feature, field, value):
    if isinstance(value, str):
        return _LEGACY_DEFAULTS.get((feature, field), {}).get(value)
    return None


def supports_feature_value(feature, field, value):
    """Check compatibility without resolving any platform-dependent default."""
    return _literal_value(field, value) is not None or _legacy_resolver(feature, field, value) is not None


def resolve_feature_value(feature, field, value, device_config):
    """Return a literal state or canonical boolean, without evaluating config text."""
    literal = _literal_value(field, value)
    if literal is not None:
        return literal
    resolve_default = _legacy_resolver(feature, field, value)
    if resolve_default is not None:
        localhost = device_config.get("DEVICE_METADATA", {}).get("localhost", {})
        runtime = device_config.get("DEVICE_RUNTIME_METADATA", {})
        try:
            return resolve_default(localhost, runtime)
        except KeyError as error:
            raise FeatureConfigError(
                "Platform metadata unavailable for FEATURE|{} field {}".format(feature, field)
            ) from error
    raise FeatureConfigError("Invalid FEATURE|{} field {}".format(feature, field))
