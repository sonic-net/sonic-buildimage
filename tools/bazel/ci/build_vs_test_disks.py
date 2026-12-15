"""Install and boot Azure's VS or VPP test disks on the runner from its existing ONIE installer."""

import argparse
import errno
import grp
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tarfile
import tempfile

from tools.bazel import build_container_batch, build_helpers
from tools.bazel.ci.artifact_validation import path_name
from tools.bazel.ci.vs_host_base import bazel_binary


def vpp_frr_image_id(target):
    """Hash the Docker config from the FRR archive Make installed in sonic-vpp.bin."""
    listed = (target / "sonic-vpp.bin.dockers").read_text().splitlines()
    variants = {"target/docker-fpm-frr.gz", "target/docker-fpm-frr-dbg.gz"}
    selected = [line for line in listed if line in variants]
    if len(selected) != 1:
        raise ValueError("Expected exactly one FRR archive in sonic-vpp.bin.dockers")
    with tarfile.open(target / Path(selected[0]).name, "r:gz") as archive:
        def metadata(name):
            # Docker save can use <id>.json or blobs/sha256/<id>. Read the
            # declared regular file in place and never extract layer contents.
            name = path_name(name)
            members = [m for m in archive.getmembers() if path_name(m.name) == name]
            if len(members) != 1 or not members[0].isfile() or members[0].size > 16 * 1024 * 1024:
                raise ValueError(f"Expected one regular Docker metadata file: {name}")
            return archive.extractfile(members[0]).read()

        manifest = json.loads(metadata("manifest.json"))
        if (not isinstance(manifest, list) or len(manifest) != 1 or not isinstance(manifest[0], dict)
                or not isinstance(manifest[0].get("Config"), str)):
            raise ValueError("Expected a single Docker image configuration in the FRR manifest")
        config = metadata(manifest[0]["Config"])
        document = json.loads(config)
        if not isinstance(document, dict) or not isinstance(document.get("rootfs"), dict):
            raise ValueError("Invalid FRR image configuration")
        return "sha256:" + hashlib.sha256(config).hexdigest()


def runner_kvm_prefix():
    """Try the device's kvm group only when the runner cannot open it directly."""
    device = "/dev/kvm"
    try:
        with open(device, "r+b", buffering=0):
            return []
    except OSError as error:
        if error.errno != errno.EACCES:
            return []

    uid, gid = os.getuid(), os.getgid()
    if not uid or (uid, gid) != (os.geteuid(), os.getegid()):
        return []
    try:
        info = os.stat(device, follow_symlinks=False)
        kvm_group = grp.getgrnam("kvm").gr_gid
    except (KeyError, OSError):
        return []
    groups = set(os.getgroups())
    if (not stat.S_ISCHR(info.st_mode) or not kvm_group or info.st_gid != kvm_group
            or kvm_group == gid or kvm_group in groups):
        return []
    groups.add(kvm_group)
    prefix = [
        "/usr/bin/sudo", "-n", "--", "/usr/bin/setpriv",
        f"--reuid={uid}", f"--regid={gid}", "--groups=" + ",".join(map(str, sorted(groups))),
        "--no-new-privs", "--bounding-set=-all", "--inh-caps=-all", "--ambient-caps=-all", "--",
    ]
    # Check both the KVM API version and creation of an empty VM as the runner.
    # The pinned QEMU still makes the final acceleration decision inside Bazel.
    probe = """
import fcntl, os, sys
with open("/dev/kvm", "r+b", buffering=0) as device:
    if fcntl.ioctl(device, 0xAE00, 0) != 12:
        sys.exit(1)
    os.close(fcntl.ioctl(device, 0xAE01, 0))
"""
    try:
        result = subprocess.run([*prefix, "/usr/bin/python3", "-I", "-c", probe],
                                env={"PATH": os.defpath}, stdin=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode:
        return []
    print("The runner can create a VM with the supplementary kvm group.", flush=True)
    return prefix


def run_disk_build(command, try_kvm_group):
    prefix = runner_kvm_prefix() if try_kvm_group else []
    if not prefix:
        subprocess.run(command, check=True)
        return
    # Restore the build environment after setpriv drops root. This keeps the
    # original HOME and caches without passing build credentials on argv or
    # exposing the privileged launcher to checkout-controlled environment hooks.
    exec_user = ("import json, os, sys\n"
                 "os.chdir(sys.argv[1])\n"
                 "os.execvpe(sys.argv[2], sys.argv[2:], json.load(sys.stdin))")
    subprocess.run([*prefix, "/usr/bin/python3", "-I", "-c", exec_user, os.getcwd(), *command],
                   env={"PATH": os.defpath}, input=json.dumps(dict(os.environ)).encode(), check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vpp", action="store_true", help="Install the VPP job's Make-built ONIE image")
    parser.add_argument("--try-runner-kvm-group", action="store_true",
                        help="Try the runner's disk build with the device's supplementary kvm group")
    args = parser.parse_args()
    vs = "//tools/bazel/image/vs:"
    settings = {vs + "kvm_probe_acceleration": "true"}
    if args.vpp:
        settings[vs + "kvm_expected_frr_id"] = vpp_frr_image_id(Path("target"))
        disks = {"//tools/bazel/image/vpp:sonic-vpp.img.gz": Path("target/sonic-vpp.img.gz")}
    else:
        settings[vs + "kvm_installer"] = "//:target/sonic-vs.bin"
        settings[vs + "kvm_require_docker_bundle"] = "true"
        bundles = Path("artifacts/vs-disks")
        disks = {
            vs + "sonic-vs.img.gz": bundles / "1asic/sonic-vs.img.gz",
            vs + "sonic-4asic-vs.img.gz": bundles / "4asic/sonic-4asic-vs.img.gz",
            vs + "sonic-6asic-vs.img.gz": bundles / "6asic/sonic-6asic-vs.img.gz",
        }
    cache_directory = os.environ.get("SONIC_BAZEL_CACHE_SOURCE")
    options = build_container_batch.build_options(settings, "amd64", cache_directory=cache_directory)
    # Extracted repositories can contain absolute symlinks into the slave's
    # output base (e.g. rules_python's bin/python3). Materialize them beside
    # this invocation's output base. Downloaded archives and actions are shared.
    options = [option for option in options if not option.startswith("--repo_contents_cache=")]
    for index, option in enumerate(options):
        flag, equals, value = option.partition("=")
        if flag not in ("--repository_cache", "--disk_cache", "--distdir"):
            continue
        if value == "/bazel_cache" or value.startswith("/bazel_cache/"):
            if not cache_directory:
                raise ValueError(f"Runner cache mapping requires SONIC_BAZEL_CACHE_SOURCE for {option}")
            options[index] = flag + equals + str(Path(cache_directory).expanduser().resolve()) + value[len("/bazel_cache"):]
    # The installer populates the mounted Bazelisk cache. The runner needs no
    # Bazel installation on PATH. Explicit binary paths support local runs.
    bazel = os.environ.get("BAZEL", "bazel")
    if bazel == "bazel":
        try:
            bazel = bazel_binary()
        except ValueError:
            raise SystemExit("Runner could not find the verified Make build's Bazel binary in its Bazelisk cache or PATH") from None
    # Keep multi-GiB disk outputs on the runner's prepared build volume.
    with tempfile.TemporaryDirectory(prefix="vs-test-disks-", dir=cache_directory) as directory:
        events = Path(directory) / "disk.jsonl"
        # no-cache on the VM action excludes disk/remote hits, but Bazel's
        # incremental action cache can still skip an up-to-date local output.
        # Use a private batch invocation so every run probes this runner's accelerator.
        run_disk_build([
            bazel, "--batch", "--output_base=" + str(Path(directory) / "bazel"),
            build_container_batch.EXPORT_POLICY, "build", *options,
            "--repo_contents_cache=" + str(Path(directory) / "repos"),
            # The Make checkout already has its own bazel-bin/bazel-out links.
            "--experimental_convenience_symlinks=ignore",
            "--build_event_json_file=" + str(events),
            "--nobuild_event_json_file_path_conversion",
            "--experimental_build_event_output_group_mode=default=inline_only",
            *disks,
        ], args.try_runner_kvm_group)
        outputs = build_container_batch.archive_outputs(events, set(disks))
        for label, destination in disks.items():
            build_helpers.export_archive(outputs[label], destination)


if __name__ == "__main__":
    main()
