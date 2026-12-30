"""Run native consumers with Common's declared transitive runtime payload."""

load("@rules_python//python:py_test.bzl", "py_test")

def common_runtime_test(
        name,
        binary,
        test_args = [],
        data = [],
        runtime = "@sonic_swss_common//tools/bazel/runtime:test_runtime",
        **kwargs):
    """Wrap a native test without relying on libraries installed on the host."""
    # run_with_runtime.py unpacks the Debian runtime payload with tarfile's
    # data filter. Host python3 can lack its relative-link fix (gh-107845;
    # Ubuntu 22.04 ships 3.10.12), so run it on the hermetic interpreter.
    py_test(
        name = name,
        srcs = ["@sonic_swss_common//tools/bazel/runtime:run_with_runtime.py"],
        main = "@sonic_swss_common//tools/bazel/runtime:run_with_runtime.py",
        python_version = "3.13",
        legacy_create_init = False,
        args = [
            "$(rootpath @sonic_build_infra//tools/build_tools:patchelf)",
            "$(rootpath " + runtime + ")",
            "-",
        ] + select({
            "@sonic_swss_common//tools/bazel:yang_modules_enabled": ["enabled"],
            "//conditions:default": ["disabled"],
        }) + ["$(rootpath " + binary + ")"] + test_args,
        data = [runtime, binary, "@sonic_build_infra//tools/build_tools:patchelf"] + data,
        **kwargs
    )
