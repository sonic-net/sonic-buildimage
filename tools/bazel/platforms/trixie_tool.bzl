"""Run a build-time tool that needs Trixie's userland on any build host.

Some tools that run during the build depend on Trixie APT libraries:
sonic-cfggen imports Common's native binding, and FRR's clippy is launched
with its Trixie runtime payloads. They cannot use the C library of a build host
older than Trixie. When the execution platform is a Trixie platform, the tool
is unchanged. Otherwise the whole tool is built for x86_64_trixie_loader, so
only x86_64 build hosts are covered. Its payloads then come from Trixie, and
//tools/bazel/python:trixie_loader_toolchain starts Python tools with the
Trixie loader and C libraries.
"""

load("@aspect_bazel_lib//lib:copy_file.bzl", "COPY_FILE_TOOLCHAINS", "copy_file_action")

_LOADER = Label(":x86_64_trixie_loader")
_KEEP = [
    str(Label("@sonic_build_infra//platforms:x86_64_trixie")),
    str(Label("@sonic_build_infra//platforms:aarch64_trixie")),
    str(_LOADER),
]

def _trixie_impl(settings, _attr):
    platforms = settings["//command_line_option:platforms"]
    if len(platforms) == 1 and str(platforms[0]) in _KEEP:
        return {"//command_line_option:platforms": platforms}
    return {"//command_line_option:platforms": [_LOADER]}

_trixie = transition(
    implementation = _trixie_impl,
    inputs = ["//command_line_option:platforms"],
    outputs = ["//command_line_option:platforms"],
)

def _trixie_tool_impl(ctx):
    default = ctx.attr.binary[0][DefaultInfo]
    executable = ctx.actions.declare_file(ctx.label.name)
    # Both py_binary and native_runtime_binary locate their own runfiles.
    # Copy the launcher so FRR's realpath still finds this target's .runfiles.
    copy_file_action(ctx, default.files_to_run.executable, executable)
    return [DefaultInfo(executable = executable, runfiles = default.default_runfiles)]

trixie_tool = rule(
    implementation = _trixie_tool_impl,
    executable = True,
    toolchains = COPY_FILE_TOOLCHAINS,
    attrs = {
        "binary": attr.label(mandatory = True, executable = True, cfg = _trixie),
        "_allowlist_function_transition": attr.label(
            default = "@bazel_tools//tools/allowlists/function_transition_allowlist",
        ),
    },
    doc = "Build an execution tool for the Trixie platform when the build host is not Trixie.",
)
