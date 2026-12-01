"""Check the inputs to ONIE and the serial status gate for Azure VS disks."""

import io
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

    def test_install_and_boot_use_the_vs_guest_resources(self):
        """Both QEMU invocations fit the Bazel worker's VM reservation."""
        args = SimpleNamespace(qemu=Path("qemu"), qemu_data=Path("firmware"), guest_memory_mib=6144,
                               installer_media=Path("installer.ext2"), recovery=Path("onie.iso"))
        with mock.patch.object(build_kvm.pexpect, "spawn") as spawn:
            spawn.return_value.isalive.return_value = False
            for installing in (True, False):
                with self.subTest(installing=installing):
                    with build_kvm.guest(args, Path("sonic.qcow2"), None, installing):
                        command = spawn.call_args.args[1]
                        self.assertEqual(command[command.index("-m") + 1], str(args.guest_memory_mib))
                        self.assertIn("+ssse3", command[command.index("-cpu") + 1].split(","))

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
