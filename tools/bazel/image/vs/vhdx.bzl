"""Export the BIOS disk for Azure Hyper-V jobs that consume a dynamic VHDX."""

_KUBERNETES_MASTER = "//tools/bazel/image/vs:include_kubernetes_master"
_QEMU = "@rules_qemu//qemu:exec_toolchain_type"

def _disk_configuration(settings, attr):
    # Keep all of the caller's build options, enabling the master payload
    # specifically for the sonic-vs-k8s.vhdx.gz product.
    return {_KUBERNETES_MASTER: attr.kubernetes_master or settings[_KUBERNETES_MASTER]}

_disk_transition = transition(
    implementation = _disk_configuration,
    inputs = [_KUBERNETES_MASTER],
    outputs = [_KUBERNETES_MASTER],
)

def _vhdx_impl(ctx):
    output = ctx.actions.declare_file(ctx.label.name)
    args = ctx.actions.args()
    args.add("--qemu-img", ctx.toolchains[_QEMU].qemu_img)
    args.add("--pigz", ctx.executable._pigz)
    args.add("--disk", ctx.file.disk)
    args.add("--output", output)
    ctx.actions.run(
        executable = ctx.attr._converter[DefaultInfo].files_to_run,
        inputs = [ctx.file.disk],
        tools = [ctx.toolchains[_QEMU].qemu_img, ctx.attr._pigz[DefaultInfo].files_to_run],
        arguments = [args],
        outputs = [output],
        mnemonic = "VsHyperVDisk",
        progress_message = "Converting the installed VS disk to %{label}",
    )
    return [DefaultInfo(files = depset([output]))]

vs_vhdx = rule(
    implementation = _vhdx_impl,
    attrs = {
        "disk": attr.label(cfg = _disk_transition, allow_single_file = True, mandatory = True),
        "kubernetes_master": attr.bool(default = False),
        "_allowlist_function_transition": attr.label(default = "@bazel_tools//tools/allowlists/function_transition_allowlist"),
        "_converter": attr.label(default = Label(":convert_vhdx"), executable = True, cfg = "exec"),
        "_pigz": attr.label(default = Label("@sonic_build_infra//tools/build_tools:pigz"), executable = True, cfg = "exec"),
    },
    toolchains = [_QEMU],
)
