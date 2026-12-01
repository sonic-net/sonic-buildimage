"""Install one configured VS ONIE installer onto QEMU disks."""

_QEMU = "@rules_qemu//qemu:exec_toolchain_type"
_GUEST_MEMORY_MIB = 6144
_QEMU_OVERHEAD_MIB = 1024

def _media_impl(ctx):
    output = ctx.actions.declare_file(ctx.label.name + ".ext2")
    args = ctx.actions.args()
    args.add("media")
    args.add("--installer", ctx.file.installer)
    args.add("--mke2fs", ctx.executable._mke2fs)
    args.add("--output", output)
    ctx.actions.run(
        executable = ctx.attr._builder[DefaultInfo].files_to_run,
        arguments = [args],
        inputs = [ctx.file.installer],
        tools = [ctx.attr._mke2fs[DefaultInfo].files_to_run],
        outputs = [output],
        mnemonic = "VsInstallerMedia",
    )
    return [DefaultInfo(files = depset([output]))]

vs_installer_media = rule(
    implementation = _media_impl,
    attrs = {
        "installer": attr.label(allow_single_file = True, mandatory = True),
        "_builder": attr.label(default = Label(":build_kvm"), executable = True, cfg = "exec"),
        "_mke2fs": attr.label(default = Label("@sonic_build_infra//tools/build_tools:mke2fs"), executable = True, cfg = "exec"),
    },
)

def _vm_resources(os_name, inputs_size):
    # Reserve the guest RAM plus space for QEMU (including translated code on TCG).
    return {"cpu": 1, "memory": _GUEST_MEMORY_MIB + _QEMU_OVERHEAD_MIB}

def _disk_impl(ctx):
    qemu = ctx.toolchains[_QEMU]
    output = ctx.actions.declare_file(ctx.label.name)
    outputs = [output]
    args = ctx.actions.args()
    args.add("disk")
    args.add("--qemu", qemu.qemu_system)
    args.add("--qemu-img", qemu.qemu_img)
    args.add("--qemu-data", qemu.system_data_anchor)
    args.add("--installer-media", ctx.file.media)
    args.add("--recovery", ctx.file.recovery)
    args.add("--platform", ctx.attr.platform)
    args.add("--asics", ctx.attr.asics)
    args.add("--guest-memory-mib", _GUEST_MEMORY_MIB)
    args.add("--config", ctx.file._config)
    args.add("--image-config", ctx.file._image_config)
    args.add("--pigz", ctx.executable._pigz)
    args.add("--output", output)
    nvram = []
    if ctx.attr.uefi:
        nvram = [ctx.actions.declare_file(ctx.label.name[:-len(".img.gz")] + "_vars.fd")]
        args.add("--uefi-vars", nvram[0])
        outputs.extend(nvram)
    ctx.actions.run(
        executable = ctx.attr._builder[DefaultInfo].files_to_run,
        arguments = [args],
        inputs = depset(
            direct = [ctx.file.recovery, ctx.file.media, ctx.file._config, ctx.file._image_config],
            transitive = [qemu.system_data_files],
        ),
        tools = [qemu.qemu_system, qemu.qemu_img, ctx.attr._pigz[DefaultInfo].files_to_run],
        outputs = outputs,
        resource_set = _vm_resources,
        mnemonic = "VsKvmImage",
        progress_message = "Installing and booting %{label} under QEMU",
    )
    return [DefaultInfo(files = depset([output])), OutputGroupInfo(nvram = depset(nvram))]

vs_kvm_disk = rule(
    implementation = _disk_impl,
    attrs = {
        "media": attr.label(allow_single_file = True, mandatory = True),
        "recovery": attr.label(allow_single_file = True, mandatory = True),
        "platform": attr.string(mandatory = True),
        "asics": attr.int(mandatory = True),
        "uefi": attr.bool(),
        "_config": attr.label(default = Label(":kvm_login_config"), allow_single_file = True),
        "_image_config": attr.label(default = Label("//:onie-image.conf"), allow_single_file = True),
        "_builder": attr.label(default = Label(":build_kvm"), executable = True, cfg = "exec"),
        "_pigz": attr.label(default = Label("@sonic_build_infra//tools/build_tools:pigz"), executable = True, cfg = "exec"),
    },
    toolchains = [_QEMU],
)
