"""Check the inputs to ONIE and the serial status gate for Azure VS disks."""

import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import pexpect

from check_install import check_boot
from tools.bazel.image.vs import build_kvm


class KvmDiskTest(unittest.TestCase):
    def qemu_fixture(self, root, response=None, error=None):
        """Supply the QEMU process boundary without depending on the host's KVM."""
        qemu = root / "qemu"
        qemu.write_text("#!" + sys.executable + "\n" +
                        "import json, pathlib, sys\n" +
                        f"root = pathlib.Path({str(root)!r})\n" +
                        "(root / 'qemu-arguments.json').write_text(json.dumps(sys.argv[1:]))\n" +
                        (f"print({error!r}, file=sys.stderr)\nsys.exit(1)\n" if error else
                         "(root / 'qmp-requests.json').write_text(json.dumps(\n"
                         "    [json.loads(line) for line in sys.stdin if line.strip()]))\n" +
                         f"print({response!r})\n"))
        qemu.chmod(0o755)
        return qemu

    def test_probe_uses_the_accelerator_qemu_actually_selected(self):
        """A runner may have KVM compiled into QEMU but inaccessible to the action."""
        for present, enabled, accelerator in [(True, True, "kvm"), (True, False, "tcg"), (False, False, "tcg")]:
            with self.subTest(present=present, enabled=enabled), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                reply = {"return": {"enabled": enabled, "present": present}, "id": "kvm"}
                qemu = self.qemu_fixture(root, response=json.dumps(reply))
                args = SimpleNamespace(qemu=qemu, qemu_data=root, guest_memory_mib=6144)
                self.assertEqual(build_kvm.probe_kvm(args), accelerator)
                command = json.loads((root / "qemu-arguments.json").read_text())
                self.assertEqual(command[command.index("-machine") + 1], "q35,smm=on,accel=kvm:tcg")
                self.assertIn("-S", command)
                requests = json.loads((root / "qmp-requests.json").read_text())
                self.assertEqual([request["execute"] for request in requests],
                                 ["qmp_capabilities", "query-kvm", "quit"])
                self.assertEqual(requests[1]["id"], "kvm")

    def test_probe_rejects_invalid_qmp_evidence(self):
        """Only an explicit boolean state from query-kvm can select emulation."""
        for reply in [
            {"return": {"enabled": True, "present": False}, "id": "kvm"},
            {"return": {"enabled": "false", "present": True}, "id": "kvm"},
            {"return": {"enabled": False}, "id": "kvm"},
            {"error": {"class": "CommandNotFound"}, "id": "kvm"},
            {"return": {"enabled": False, "present": True}, "id": "other"},
            "invalid JSON",
        ]:
            with self.subTest(reply=reply), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                response = json.dumps(reply) if isinstance(reply, dict) else reply
                args = SimpleNamespace(qemu=self.qemu_fixture(root, response=response), qemu_data=root)
                with self.assertRaisesRegex(RuntimeError, "QMP"):
                    build_kvm.probe_kvm(args)

    def test_disk_entrypoint_stops_on_a_broken_qemu_probe(self):
        """A broken QEMU process or protocol stops the disk CLI before image creation."""
        for error in ("QEMU could not load BIOS", None):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                qemu = self.qemu_fixture(root, response="invalid QMP response", error=error)
                forbidden = root / "image-tool"
                forbidden.write_text("#!" + sys.executable + "\nfrom pathlib import Path\n" +
                                     f"Path({str(root / 'image-tool-called')!r}).touch()\n")
                forbidden.chmod(0o755)
                config = root / "config"
                config.write_text("DEFAULT_USERNAME=admin\nDEFAULT_PASSWORD=test-password\n")
                image_config = root / "image-config"
                image_config.write_text("KVM_IMAGE_DISK_SIZE=1\n")
                media = root / "installer.ext2"
                media.write_bytes(b"existing installer media")
                output = root / "sonic-vs.img.gz"
                command = [sys.executable, "-B", str(Path(build_kvm.__file__).resolve()), "disk",
                           "--probe-kvm", "--qemu", str(qemu), "--qemu-img", str(forbidden),
                           "--qemu-data", str(root), "--installer-media", str(media),
                           "--recovery", str(root / "onie.iso"), "--config", str(config),
                           "--image-config", str(image_config), "--pigz", str(forbidden),
                           "--output", str(output), "--guest-memory-mib", "6144",
                           "--platform", "x86_64-kvm_x86_64-r0", "--asics", "1"]
                env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
                result = subprocess.run(command, capture_output=True, text=True, env=env, timeout=10)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(error or "QMP", result.stderr)
                self.assertFalse(output.exists())
                self.assertFalse((root / "image-tool-called").exists())
                invoked = json.loads((root / "qemu-arguments.json").read_text())
                self.assertEqual(invoked[invoked.index("-machine") + 1], "q35,smm=on,accel=kvm:tcg")

    def test_onie_installer_disk(self):
        """The guest finds the exact configured executable at /onie-installer.bin."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installer, output = root / "selected.bin", root / "media.ext2"
            installer.write_bytes(b"ONIE installer payload\x00\xff")
            build_kvm.prepare_media(SimpleNamespace(installer=installer, output=output, mke2fs=mke2fs))
            self.assertEqual(output.stat().st_size, 6 * 1024**3)
            package = subprocess.check_output([debugfs, "-R", "cat /onie-installer.bin", output])
            self.assertEqual(package, installer.read_bytes())
            stat = subprocess.check_output([debugfs, "-R", "stat /onie-installer.bin", output], text=True)
            self.assertRegex(stat, r"Mode:\s+0755")

    def test_large_installer_media_matches_make(self):
        """Round the payload and its 20% ext2 allowance up before adding 128 MiB."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installer, output = root / "large.bin", root / "media.ext2"
            with installer.open("wb") as stream:
                stream.truncate(6145 * build_kvm.MIB + 1)
            # Keep the fixture sparse. The small-payload test exercises real ext2 import.
            with mock.patch.object(build_kvm.shutil, "copyfile", side_effect=os.link):
                build_kvm.prepare_media(SimpleNamespace(installer=installer, output=output, mke2fs="/bin/true"))
            self.assertEqual(output.stat().st_size, (6146 + 1230 + 128) * build_kvm.MIB)

    def test_install_and_boot_use_the_vs_guest_resources(self):
        """Both QEMU invocations fit the Bazel worker's VM reservation."""
        args = SimpleNamespace(qemu=Path("qemu"), qemu_data=Path("firmware"), guest_memory_mib=6144,
                               installer_media=Path("installer.ext2"), recovery=Path("onie.iso"))
        with mock.patch.object(build_kvm.pexpect, "spawn") as spawn:
            spawn.return_value.isalive.return_value = False
            for installing in (True, False):
                with self.subTest(installing=installing), build_kvm.guest(args, Path("sonic.qcow2"), None, installing):
                    command = spawn.call_args.args[1]
                    self.assertEqual(command[command.index("-m") + 1], str(args.guest_memory_mib))
                    self.assertIn("+ssse3", command[command.index("-cpu") + 1].split(","))
                    self.assertEqual(command[command.index("-machine") + 1], "q35,smm=on,accel=kvm:tcg")

    def test_each_live_guest_confirms_its_accelerator(self):
        """ONIE and the installed guest independently report QMP state on their own monitor."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            qemu = root / "qemu"
            qemu.write_text("#!" + sys.executable + "\n" + """
import json, os, socket, sys, time
args = sys.argv[1:]
assert args[args.index("-machine") + 1].endswith("accel=" + os.environ["REQUESTED"])
path = args[args.index("-qmp") + 1].removeprefix("unix:").removesuffix(",server=off")
with socket.socket(socket.AF_UNIX) as peer:
    peer.connect(path)
    with peer.makefile("rb") as commands:
        peer.sendall(b'{"QMP":{}}\\n')
        assert json.loads(commands.readline()) == {"execute":"qmp_capabilities"}
        peer.sendall(b'{"return":{}}\\n{"event":"RESUME"}\\n')
        assert json.loads(commands.readline()) == {"execute":"query-kvm", "id":"kvm"}
        state = {"present": True, "enabled": os.environ["OBSERVED"] == "kvm"}
        peer.sendall(json.dumps({"id":"kvm","return":state}).encode() + b"\\n")
time.sleep(10)
""")
            qemu.chmod(0o755)
            args = SimpleNamespace(qemu=qemu, qemu_data=root, guest_memory_mib=6144,
                                   installer_media=root / "media", recovery=root / "recovery")
            for installing, stage in [(True, "ONIE installation"), (False, "installed SONiC guest")]:
                for requested, observed in [("tcg", "tcg"), ("kvm", "kvm"), ("kvm", "tcg")]:
                    with self.subTest(installing=installing, requested=requested, observed=observed), \
                            mock.patch.dict(os.environ, {"REQUESTED": requested, "OBSERVED": observed}), \
                            mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                        guest = build_kvm.guest(args, root / "disk", None, installing, accelerator=requested)
                        if requested != observed:
                            with self.assertRaisesRegex(RuntimeError, f"{stage}: requested kvm, QMP reported tcg"), guest:
                                self.fail("Guest validation ran despite an accelerator mismatch")
                        else:
                            with guest:
                                self.assertIn(f"{stage} QMP query-kvm confirmed {requested}", output.getvalue())

    def test_ci_probes_once_and_uses_the_same_backend_for_both_boots(self):
        """ONIE and installed SONiC use the reported mode and require the FRR receipt in either case."""
        for accelerator in ("kvm", "tcg"):
            with self.subTest(accelerator=accelerator), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                config = root / "config"
                config.write_text("DEFAULT_USERNAME=admin\nDEFAULT_PASSWORD=test\nKVM_IMAGE_DISK_SIZE=1\n")
                media = root / "installer.ext2"
                media.touch()
                args = SimpleNamespace(probe_kvm=True, require_docker_bundle=True, expected_frr_id=None, asic_type=None,
                                       config=config, image_config=config, installer_media=media,
                                       output=root / "sonic.img.gz", qemu_img="qemu-img", pigz="pigz", uefi_vars=None,
                                       asics=1, platform="x86_64-kvm_x86_64-r0")
                with mock.patch.object(build_kvm, "probe_kvm", return_value=accelerator) as probe, \
                        mock.patch.object(build_kvm.subprocess, "run"), mock.patch.object(build_kvm, "guest") as guest, \
                        mock.patch.object(build_kvm, "install_from_onie"), mock.patch.object(build_kvm, "check_boot"), \
                        mock.patch.object(build_kvm, "require_command"), \
                        mock.patch.object(build_kvm, "verify_routing_image") as verify_frr:
                    build_kvm.build_disk(args)
                probe.assert_called_once_with(args)
                boots = [(call.kwargs["installing"], call.kwargs["accelerator"]) for call in guest.call_args_list]
                self.assertEqual(boots, [(True, accelerator), (False, accelerator)])
                verify_frr.assert_called_once_with(guest.return_value.__enter__.return_value, require_bundle=True, expected_id=None)

    def test_cli_selects_acceleration_and_docker_verification_independently(self):
        """An installer can preload Docker while the runner probes its hardware accelerator."""
        command = ["build_kvm", "disk", "--guest-memory-mib", "6144",
                   "--platform", "x86_64-kvm_x86_64-r0", "--asics", "1"]
        for option in ("qemu", "qemu-img", "qemu-data", "installer-media", "recovery",
                       "config", "image-config", "pigz", "output"):
            command.extend(["--" + option, option])
        for options in ([], ["--probe-kvm"], ["--require-docker-bundle"], ["--probe-kvm", "--require-docker-bundle"]):
            with self.subTest(options=options), mock.patch.object(sys, "argv", command + options), \
                    mock.patch.object(build_kvm, "build_disk") as build:
                build_kvm.main()
                args = build.call_args.args[0]
                self.assertEqual(args.probe_kvm, "--probe-kvm" in options)
                self.assertEqual(args.require_docker_bundle, "--require-docker-bundle" in options)

    def test_onie_install_still_requires_success_without_force(self):
        console = mock.Mock()
        console.expect.return_value = 0
        with mock.patch.object(build_kvm, "require_command"):
            build_kvm.install_onie_media(console)
        command = console.sendline.call_args.args[0]
        self.assertTrue(command.startswith("onie-nos-install file:///mnt/onie-media/onie-installer.bin;"))
        self.assertNotIn(" -f", command)
        patterns = console.expect.call_args.args[0]
        self.assertIn("NOS install successful", patterns[0])
        console.expect.return_value = 1
        with mock.patch.object(build_kvm, "require_command"), \
                self.assertRaisesRegex(RuntimeError, "successful SONiC install"):
            build_kvm.install_onie_media(console)

    def test_boot_log_stops_before_credentials(self):
        """Record early guest failures while withholding the entire login exchange."""
        log = io.StringIO()
        console = mock.Mock(logfile_read=log)
        # Select GRUB, reach the username and password prompts, then log in.
        console.expect.side_effect = [0, 0, 1, pexpect.TIMEOUT("no expiry prompt"), 0]
        writes = []
        console.sendline.side_effect = lambda line="": writes.append((line, console.logfile_read))
        probe = mock.Mock()
        check_boot(console, "test-user", "test-password", run_command=probe, commands=("uptime",))
        self.assertEqual(writes, [("", log), ("test-user", None), ("test-password", None), ("", None)])
        self.assertIs(console.logfile_read, log)
        probe.assert_called_once_with(console, "uptime")

    def test_failed_probe_blocks_publication(self):
        """A prompt or echoed command cannot turn a failing guest probe green."""
        console = mock.Mock()

        def console_output(pattern):
            cmd = console.sendline.call_args.args[0]
            self.assertIsNone(re.search(pattern, cmd))
            console.match = re.search(pattern, "\r\nVS-DISK-STATUS:17\r\r\n")

        console.expect.side_effect = console_output
        with self.assertRaisesRegex(RuntimeError, "status 17"):
            build_kvm.require_command(console, "false")

    def test_waits_for_slow_first_boot_import(self):
        """A cold bundle can take over ten minutes before Docker publishes its tags."""
        console = mock.Mock()
        with mock.patch.object(build_kvm, "checked_command", side_effect=[0, 75, 75, 0, 0]) as check, \
                mock.patch.object(build_kvm.time, "monotonic", side_effect=[0, 400, 900]), \
                mock.patch.object(build_kvm.time, "sleep"):
            build_kvm.verify_routing_image(console)
        self.assertEqual([call.args[1] for call in check.call_args_list],
                         [build_kvm.BOOT_BUNDLE, *[build_kvm.DOCKER_START_STATE] * 3,
                          build_kvm.VERIFIED_ROUTING_IMAGE])

    def test_failed_import_or_wrong_image_blocks_publication(self):
        """A failed service or an incorrect receipt/image emits diagnostics immediately."""
        for statuses in ([0, 1], [0, 0, 1]):
            with self.subTest(statuses=statuses):
                with mock.patch.object(build_kvm, "checked_command", side_effect=[*statuses, 0, 0, 0, 0]) as check, \
                        mock.patch.object(build_kvm.time, "sleep") as sleep:
                    with self.assertRaisesRegex(RuntimeError, "FRR image"):
                        build_kvm.verify_routing_image(mock.Mock())
                sleep.assert_not_called()
                diagnostics = [call.args[1] for call in check.call_args_list[len(statuses):]]
                self.assertTrue(any("journalctl" in cmd for cmd in diagnostics))
                self.assertTrue(any(build_kvm.RECEIPT in cmd for cmd in diagnostics))

    def test_preloaded_store_checks_frr_without_a_bundle(self):
        """A preloaded image can pass without the optional loader, receipt or inventory."""
        console = mock.Mock()
        with mock.patch.object(build_kvm, "checked_command", side_effect=[1, 0]) as check:
            build_kvm.verify_routing_image(console)
        self.assertEqual(check.call_args_list, [mock.call(console, build_kvm.BOOT_BUNDLE),
                                               mock.call(console, build_kvm.ROUTING_IMAGE)])

    def test_preloaded_frr_must_match_the_selected_archive_id(self):
        """A valid runtime/debug tag alone cannot pass VPP with stale image contents."""
        expected = "sha256:" + "a" * 64
        for repository in ("docker-fpm-frr", "docker-fpm-frr-dbg"):
            for actual in (expected, "sha256:" + "b" * 64):
                with self.subTest(repository=repository, actual=actual):
                    def run(console, command):
                        if command == build_kvm.BOOT_BUNDLE:
                            return 1
                        if "docker image inspect" not in command:
                            return 0
                        docker = """
jq() { echo "$REPO"; }
docker() {
    [ "$1 $2" = "image inspect" ] || return 1
    if [ "$3" = "--format" ]; then
        [ "$4" = '{{.Id}}' ] || return 1
        shift 2
        echo "$ID"
    fi
    [ "$3" = "--" ] && [ "$4" = "$REPO:latest" ]
}
"""
                        return subprocess.run(["sh", "-c", docker + command], capture_output=True,
                                              env={**os.environ, "REPO": repository, "ID": actual}).returncode

                    with mock.patch.object(build_kvm, "checked_command", side_effect=run):
                        if actual == expected:
                            build_kvm.verify_routing_image(None, expected_id=expected)
                        else:
                            with self.assertRaisesRegex(RuntimeError, "FRR image"):
                                build_kvm.verify_routing_image(None, expected_id=expected)

        with mock.patch.object(build_kvm, "checked_command") as check:
            with self.assertRaisesRegex(ValueError, "Invalid FRR Docker image ID"):
                build_kvm.verify_routing_image(None, expected_id="untrusted shell text")
            check.assert_not_called()

    def test_t0_cannot_pass_with_a_tag_and_no_bundle_receipt(self):
        """The runner requires inventory and receipt even if a local FRR tag exists."""
        def statuses(console, command):
            return int(command in {build_kvm.BOOT_BUNDLE, build_kvm.VERIFIED_ROUTING_IMAGE})

        with mock.patch.object(build_kvm, "checked_command", side_effect=statuses) as check:
            with self.assertRaisesRegex(RuntimeError, "FRR image"):
                build_kvm.verify_routing_image(mock.Mock(), require_bundle=True)
        commands = [c.args[1] for c in check.call_args_list]
        self.assertIn(build_kvm.VERIFIED_ROUTING_IMAGE, commands)
        self.assertNotIn(build_kvm.ROUTING_IMAGE, commands)

    def test_verification_times_boot_to_login_and_then_checks_the_required_receipt(self):
        """The T0 boot records login and Docker durations and requests the full bundle check."""
        args = SimpleNamespace(qemu_img="qemu-img", uefi_vars=None, probe_kvm=False, require_docker_bundle=True, expected_frr_id=None,
                               asics=1, asic_type=None, platform="vs")
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(build_kvm.subprocess, "run"), \
                mock.patch.object(build_kvm, "guest") as guest, mock.patch.object(build_kvm, "check_boot") as login, \
                mock.patch.object(build_kvm, "require_command"), mock.patch.object(build_kvm, "verify_routing_image") as image, \
                mock.patch.object(build_kvm.time, "monotonic", side_effect=[0, 25, 30, 72]), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as log:
            scratch = Path(directory)
            build_kvm.verify_disk(args, scratch / "sonic.qcow2", scratch, "user", "password")
        self.assertEqual(login.call_args.kwargs["commands"], ())
        image.assert_called_once_with(guest.return_value.__enter__.return_value, require_bundle=True, expected_id=None)
        self.assertIn("boot to guest login took 25.0s", log.getvalue())
        self.assertIn("Docker readiness and FRR verification took 42.0s", log.getvalue())

    def test_install_scratch_scales_with_selected_media(self):
        """Debug and Kubernetes installers get private sparse staging and swap of the same capacity."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / "kubernetes.ext2"
            with media.open("wb") as image:
                image.truncate(12 * 1024**3)
            disks = build_kvm.onie_scratch_disks(root, media)
            for serial in ("onie-staging", "onie-swap"):
                disk = (root / (serial + ".raw")).stat()
                self.assertEqual(disk.st_size, media.stat().st_size)
                self.assertLess(disk.st_blocks * 512, 1024**2)
                self.assertIn(f"virtio-blk-pci,drive={serial},serial={serial}", disks)

    def test_vpp_disk_must_boot_from_the_vpp_platform_installer(self):
        """A passing login and the shared KVM hardware ID cannot qualify a VS image as VPP."""
        image_id = "sha256:" + "f" * 64
        args = SimpleNamespace(qemu_img="qemu-img", platform="x86_64-kvm_x86_64-r0", asics=1, expected_frr_id=image_id,
                               asic_type="vpp", uefi_vars=None, probe_kvm=True, require_docker_bundle=False)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(build_kvm.subprocess, "run"), \
                mock.patch.object(build_kvm, "guest") as guest, mock.patch.object(build_kvm, "check_boot"), \
                mock.patch.object(build_kvm, "verify_routing_image") as frr, \
                mock.patch.object(build_kvm, "require_command") as probe:
            def check(console, command):
                if command.endswith("/platform_asic"):
                    self.assertEqual(command, f"grep -Fxq vpp /usr/share/sonic/device/{args.platform}/platform_asic")
                    raise RuntimeError("wrong platform type")

            probe.side_effect = check
            with self.assertRaisesRegex(RuntimeError, "wrong platform type"):
                build_kvm.verify_disk(args, Path(directory) / "disk", Path(directory), "user", "password")
            frr.assert_called_once_with(guest.return_value.__enter__.return_value, require_bundle=False, expected_id=image_id)

    def test_onie_rescue_retries_a_dropped_menu_key_before_staging_media(self):
        """The firmware can miss a key. Confirm Rescue before handing the console to the installer."""
        console = mock.Mock()
        missed = False

        def wait(text, **kwargs):
            nonlocal missed
            if text == "*ONIE: Rescue" and not missed:
                missed = True
                raise pexpect.TIMEOUT("menu did not move")

        console.expect_exact.side_effect = wait
        install = mock.Mock()
        build_kvm.install_from_onie(console, install_in_rescue=install)
        self.assertEqual([c.args[0] for c in console.send.call_args_list],
                         ["\x1b[B", "\n", "\x1b[B", "\x1b[B", "\n"])
        install.assert_called_once_with(console)
        console.expect_exact.assert_called_with("reboot: Restarting system")

    def test_onie_discovery_still_requires_the_installer_success_message(self):
        """Without staged media the Make path boots the default entry and waits for installation."""
        console = mock.Mock()
        build_kvm.install_from_onie(console)
        messages = [c.args[0] for c in console.expect_exact.call_args_list]
        self.assertNotIn("*ONIE: Rescue", messages)
        self.assertEqual(messages[-3:], ["discover: installer mode detected",
                                         "Installed SONiC base image SONiC-OS successfully",
                                         "reboot: Restarting system"])

    def test_scratch_identity_checked_before_formatting(self):
        """ONIE must refuse an unexpected block device before it formats or installs anything."""
        console = mock.Mock()
        with mock.patch.object(build_kvm, "require_command", side_effect=[None, RuntimeError("wrong device")]) as run:
            with self.assertRaisesRegex(RuntimeError, "wrong device"):
                build_kvm.install_onie_media(console)
        self.assertEqual([call.args[1] for call in run.call_args_list],
                         ['test "$(cat /sys/block/vdb/serial)" = onie-media',
                          'test "$(cat /sys/block/vdc/serial)" = onie-staging'])
        console.sendline.assert_not_called()


if __name__ == "__main__":
    mke2fs, debugfs = [Path(tool).resolve() for tool in sys.argv[1:]]
    unittest.main(argv=[sys.argv[0]])
