"""Install one configured VS ONIE installer onto QEMU disks."""

load("@bazel_skylib//rules:common_settings.bzl", "BuildSettingInfo")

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
    probe_kvm = ctx.attr._probe_kvm[BuildSettingInfo].value
    output = ctx.actions.declare_file(ctx.label.name)
    outputs = [output]
    args = ctx.actions.args()
    args.add("disk")
    if probe_kvm:
        args.add("--probe-kvm")
    if ctx.attr._require_docker_bundle[BuildSettingInfo].value:
        args.add("--require-docker-bundle")
    expected_frr = ctx.attr._expected_frr_id[BuildSettingInfo].value
    if expected_frr:
        args.add("--expected-frr-id", expected_frr)
    elif ctx.attr.asic_type == "vpp" and probe_kvm:
        fail("The VPP CI disk requires the FRR config digest from the Make installer's selected archive")
    args.add("--qemu", qemu.qemu_system)
    args.add("--qemu-img", qemu.qemu_img)
    args.add("--qemu-data", qemu.system_data_anchor)
    args.add("--installer-media", ctx.file.media)
    args.add("--recovery", ctx.file.recovery)
    args.add("--platform", ctx.attr.platform)
    args.add("--asics", ctx.attr.asics)
    if ctx.attr.asic_type:
        args.add("--asic-type", ctx.attr.asic_type)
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
        # The CI entry uses a fresh output base; exclude disk/remote hits too.
        # Probe the accelerator inside the sandbox that will run both boots.
        execution_requirements = {"no-cache": "1", "no-remote": "1"} if probe_kvm else {},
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
        "asic_type": attr.string(values = ["", "vpp"]),
        "uefi": attr.bool(),
        "_probe_kvm": attr.label(default = Label(":kvm_probe_acceleration"), providers = [BuildSettingInfo]),
        "_require_docker_bundle": attr.label(default = Label(":kvm_require_docker_bundle"), providers = [BuildSettingInfo]),
        "_expected_frr_id": attr.label(default = Label(":kvm_expected_frr_id"), providers = [BuildSettingInfo]),
        "_config": attr.label(default = Label(":kvm_login_config"), allow_single_file = True),
        "_image_config": attr.label(default = Label("//:onie-image.conf"), allow_single_file = True),
        "_builder": attr.label(default = Label(":build_kvm"), executable = True, cfg = "exec"),
        "_pigz": attr.label(default = Label("@sonic_build_infra//tools/build_tools:pigz"), executable = True, cfg = "exec"),
    },
    toolchains = [_QEMU],
)
