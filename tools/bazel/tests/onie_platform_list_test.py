"""Exercise the Make installer's platform list with cached and rebuilt device data."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
KVM = "x86_64-kvm_x86_64-r0"


class OniePlatformListTest(unittest.TestCase):
    def test_virtual_platforms_do_not_depend_on_the_last_device_package_built(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "installer").mkdir()
            (work / "onie-image.conf").write_text(
                "ONIE_IMAGE_PART_SIZE=100\nINSTALLER_PAYLOAD=test.zip\nOUTPUT_ONIE_IMAGE=target/test.bin\n")
            # Run the real ONIE recipe and capture the list handed to the packager.
            for name, command in (("onie-mk-demo.sh", 'cat "$4/platforms_asic" > "$6"'),
                                  ("sudo", 'exec "$@"')):
                executable = work / name
                executable.write_text("#!/bin/sh\n" + command + "\n")
                executable.chmod(0o755)
            devices = work / "device/virtual"
            single = devices / KVM
            single.mkdir(parents=True)
            multi = {"x86_64-kvm_x86_64_4_asic-r0", "x86_64-kvm_x86_64_6_asic-r0"}
            hardware = "x86_64-hardware-r0"
            for name in (*multi, hardware):
                (devices / name).mkdir()
                (devices / name / "platform_asic").write_text(("vs" if name in multi else "asic") + "\n")

            for previous in (None, "vs", "vpp"):
                if previous:
                    (single / "platform_asic").write_text(previous + "\n")
                for target, expected in (("vs", {KVM, *multi}), ("vpp", {KVM}), ("alpinevs", {KVM}),
                                         ("asic", {hardware}),
                                         ("generic", {*multi, hardware} | ({KVM} if previous else set()))):
                    with self.subTest(previous=previous, target=target):
                        subprocess.run(["bash", str(ROOT / "build_image.sh")], cwd=work, check=True,
                                       capture_output=True, env=dict(os.environ, IMAGE_TYPE="onie",
                                           TARGET_MACHINE=target, TARGET_PLATFORM="x86_64",
                                           PATH=str(work) + os.pathsep + os.defpath))
                        result = (work / "target/test.bin").read_text().splitlines()
                        self.assertCountEqual(result, expected)
