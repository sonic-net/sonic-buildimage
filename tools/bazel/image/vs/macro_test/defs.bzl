"""Loading-only regression for the real image macro, not a rule-call mock."""

load("//tools/bazel/image/vs:defs.bzl", "sonic_vs_image")

_INTERMEDIATES = [
    "host_control_fixture",
    "host_unpacked",
    "host_accounts",
    "host_package_configuration",
    "host_services",
    "host_configuration",
    "host_ldcache",
    "host_python_cleanup",
    "initramfs",
    "module_indexes",
    "kernel_links",
    "kdump_configuration",
    "kdump_initramfs",
    "kdump_installed_initramfs_audit",
    "kdump_installed",
    "host_installed",
    "squashfs",
    "docker_store",
]

def _assert_equal(actual, expected):
    if actual != expected:
        fail("image macro naming mismatch:\nactual: %s\nexpected: %s" % (actual, expected))

def _instance(name, platform = "vs", legacy_names = False):
    before = native.existing_rules()
    sonic_vs_image(
        name = name,
        apt_packages = [],
        source_payloads = {"fixture": "//fixture:payload"},
        source_metadata = {"//fixture:metadata": ["fixture"]},
        direct_controls = {},
        fips_payloads = {},
        fips_controls = {},
        python_runtime = "//fixture:python",
        images = {"//fixture:oci": "fixture:{version},fixture:latest"},
        local_images = {"//fixture:oci": "fixture"},
        debug = False,
        image_version = "//fixture:version",
        build_identity = "//fixture:identity.json",
        build_values = {"lastchg_day": "20777"},
        platform_archive = "//fixture:platform.tar",
        platforms_asic = "//fixture:platforms_asic",
        containers = "//fixture:containers.json",
        machine_conf = "//fixture:machine.conf",
        platform = platform,
        legacy_names = legacy_names,
    )
    rules = {key: value for key, value in native.existing_rules().items() if key not in before}
    prefix = "" if legacy_names else name + "_"
    _assert_equal(sorted(rules), sorted([prefix + suffix for suffix in _INTERMEDIATES] + [name]))
    if prefix:
        # Namespace normalization alone would hide a missing prefix. Reject
        # references to legacy intermediates before comparing rule attributes.
        for target, attrs in rules.items():
            encoded = json.encode({key: value for key, value in attrs.items() if not key.startswith("generator_")})
            for suffix in _INTERMEDIATES:
                for label in [":" + suffix, "//" + native.package_name() + ":" + suffix, str(Label(":" + suffix))]:
                    if json.encode(label) in encoded:
                        fail("unscoped internal reference from %s to %s" % (target, label))
    for suffix, output in {
        "initramfs": "initrd.img",
        "kdump_initramfs": "kdump-initrd.img",
        "squashfs": "sonic-%s.squashfs" % platform,
        "docker_store": "dockerfs.tar",
    }.items():
        _assert_equal(rules[prefix + suffix]["out"], prefix + output)
    _assert_equal(rules[name]["out"], name)
    _assert_equal(rules[name]["installer_variables"]["OUTPUT_RAW_IMAGE"], "target/sonic-%s.raw" % platform)
    return rules

def _normalized(rules, name, legacy_names = False, platform = "vs"):
    # Compare every declared attribute, including ordered layers, controls and
    # the nested kdump audit filegroup. Only the intended namespace and platform
    # filename differences may change. Generator metadata is not a rule input.
    prefix = "" if legacy_names else name + "_"
    result = {}
    for target, attrs in rules.items():
        attrs = {key: value for key, value in attrs.items() if not key.startswith("generator_")}
        encoded = json.encode(attrs)
        if prefix:
            encoded = encoded.replace(prefix, "")
        encoded = encoded.replace(name, "IMAGE")
        encoded = encoded.replace("sonic-%s.squashfs" % platform, "sonic-vs.squashfs")
        encoded = encoded.replace("target/sonic-%s.raw" % platform, "target/sonic-vs.raw")
        key = "IMAGE" if target == name else target[len(prefix):]
        result[key] = encoded
    return result

def image_macro_naming_test():
    """Assert coexistence, same-platform independence and legacy compatibility."""
    legacy = _normalized(_instance("legacy.bin", legacy_names = True), "legacy.bin", legacy_names = True)
    for name, platform in [("vs.bin", "vs"), ("vpp.bin", "vpp"), ("other-vs.bin", "vs")]:
        actual = _normalized(_instance(name, platform = platform), name, platform = platform)
        _assert_equal(actual, legacy)
    native.filegroup(name = "passed")
