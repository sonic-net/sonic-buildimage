"""Build package, OCI payload and controls together from the reviewed backport."""

def _perl_modules_impl(ctx):
    package = ctx.actions.declare_file(ctx.label.name + ".deb")
    runtime = ctx.actions.declare_file(ctx.label.name + ".tar")
    control = ctx.actions.declare_file(ctx.label.name + ".control")
    control_tar = ctx.actions.declare_file(ctx.label.name + ".control.tar")
    args = ctx.actions.args()
    args.add("--suite", ctx.attr.suite)
    args.add("--input", ctx.file.base_deb)
    args.add("--output", package)
    args.add("--runtime", runtime)
    args.add("--control", control)
    args.add("--control-tar", control_tar)
    args.add_all(ctx.files.base_controls, before_each = "--base-control")
    args.add("--dpkg-deb", ctx.file._package_tools.path + "/bin/dpkg-deb")
    args.add("--dpkg", ctx.file._package_tools.path + "/bin/dpkg")
    args.add("--patch-tool", ctx.executable._patch)
    args.add("--perl", ctx.executable._perl)
    ctx.actions.run(
        executable = ctx.executable._rebuild,
        arguments = [args],
        inputs = [ctx.file.base_deb, ctx.file._package_tools] + ctx.files.base_controls,
        tools = [
            ctx.attr._patch[DefaultInfo].files_to_run,
            ctx.attr._perl[DefaultInfo].files_to_run,
        ],
        outputs = [package, runtime, control, control_tar],
        mnemonic = "PerlModulesSecurityBackport",
    )
    return [
        DefaultInfo(files = depset([runtime])),
        OutputGroupInfo(deb = depset([package]), control = depset([control]), control_tar = depset([control_tar])),
    ]

perl_modules = rule(
    implementation = _perl_modules_impl,
    attrs = {
        "suite": attr.string(mandatory = True, values = ["bookworm", "trixie"]),
        "base_deb": attr.label(mandatory = True, allow_single_file = [".deb"]),
        "base_controls": attr.label_list(allow_files = True),
        "_rebuild": attr.label(default = Label(":rebuild_tool"), executable = True, cfg = "exec"),
        "_package_tools": attr.label(default = Label("@sonic_build_infra//tools/build_tools:kernel_runtime"), allow_single_file = True, cfg = "exec"),
        "_patch": attr.label(default = Label("@sonic_build_infra//tools/build_tools:patch"), executable = True, cfg = "exec"),
        "_perl": attr.label(default = Label("@sonic_build_infra//tools/build_tools:perl"), executable = True, cfg = "exec"),
    },
)
