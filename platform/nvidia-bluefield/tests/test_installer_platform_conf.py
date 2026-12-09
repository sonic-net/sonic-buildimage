#
# SPDX-FileCopyrightText: NVIDIA CORPORATION & AFFILIATES
# Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

"""Tests for the BlueField installer hook in platform/nvidia-bluefield/platform.conf.

Run from the repository root, on a host with dash (the Debian Almquist shell,
available on any Debian or Ubuntu host and in the SONiC slave image):
    python3 -m unittest discover -s platform/nvidia-bluefield/tests
For the slave image, run 'make sonic-slave-bash', then the same command.

* Contract tests check that the shared installer scripts still provide what
  platform.conf relies on, so a change to install.sh fails here and not
  silently on a DPU.
* Behaviour tests run platform.conf under dash with the trap_push helper from
  install.sh, as install.sh does, with stub commands in place of bfrec, mount,
  umount and logger. dash is /bin/sh on Debian, so it is the shell that runs
  install.sh, and platform.conf with it, on the DPU. Running the hook under
  dash makes shell syntax that only bash accepts fail here. Without dash,
  every behaviour test fails.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PLATFORM_CONF = REPO / "platform/nvidia-bluefield/platform.conf"
INSTALL_SH = REPO / "installer/install.sh"
DEFAULT_PLATFORM_CONF = REPO / "installer/default_platform.conf"
BUILD_IMAGE_SH = REPO / "build_image.sh"
ONIE_MK_DEMO = REPO / "onie-mk-demo.sh"
ONIE_IMAGE_CONF = REPO / "onie-image.conf"

CAPSULE = "/lib/firmware/mellanox/boot/capsule/boot_update2.cap"
BIOS_FILE = "/sys/class/dmi/id/bios_version"
WARNING = "WARNING: BlueField boot firmware (ATF/UEFI) was NOT updated."
ERROR = "ERROR: BlueField boot firmware (ATF/UEFI) was NOT updated."
# dash, the Debian Almquist shell: /bin/sh on Debian, and so the shell that runs
# install.sh and platform.conf on the DPU. Debian and Ubuntu always install it.
DASH = shutil.which("dash")
NO_DASH_MESSAGE = ("dash (the Debian Almquist shell, /bin/sh on the DPU) was not found, "
                   "so platform.conf cannot be run as the installer runs it. "
                   "Install dash (apt-get install dash), run the tests on a Debian host, "
                   "or run them in the build container: 'make sonic-slave-bash', then "
                   "'python3 -m unittest discover -s platform/nvidia-bluefield/tests'.")


def trap_push_helper():
    """The _trap_push definition from install.sh, used as is by the tests."""
    match = re.search(r"^_trap_push\(\) \{.*?^_trap_push true$", INSTALL_SH.read_text(),
                      re.M | re.S)
    if match is None:
        raise AssertionError("the _trap_push helper was not found in installer/install.sh")
    return match.group(0)


class InstallerContract(unittest.TestCase):
    """The shared installer must keep providing what platform.conf uses."""

    def test_install_sh_sources_platform_conf(self):
        # install.sh must load ./platform.conf. This is the only way the hook
        # gets into the installer; without it the boot firmware is never updated.
        self.assertIn(". ./platform.conf", INSTALL_SH.read_text())

    def test_install_sh_defines_the_names_platform_conf_uses(self):
        # install.sh must still define everything the hook reads: the
        # _trap_push helper, install_env (sonic, onie or build), image_dir
        # ("image-<version>") and demo_mnt ("/host" in SONiC). If one of them
        # is renamed or removed, the hook silently stops working.
        text = INSTALL_SH.read_text()
        self.assertIn("trap_push()", trap_push_helper())
        for name in ("install_env=", 'image_dir="image-', 'demo_mnt="/host"'):
            self.assertIn(name, text, name)
        # FILESYSTEM_SQUASHFS, the name of the image file, comes from
        # onie-image.conf, which install.sh sources.
        self.assertIn(". ./onie-image.conf", text)
        self.assertIn("FILESYSTEM_SQUASHFS=fs.squashfs", ONIE_IMAGE_CONF.read_text())

    def test_install_sh_unpacks_the_image_before_bootloader_menu_config(self):
        # install.sh must unpack the new image before it calls
        # bootloader_menu_config(), which loads platform.conf the second time.
        # The hook reads the new image's fs.squashfs, so it must be on disk then.
        text = INSTALL_SH.read_text()
        self.assertLess(text.index("unzip -o $INSTALLER_PAYLOAD"),
                        text.index("bootloader_menu_config"))

    def test_bootloader_menu_config_sources_platform_conf_last_among_traps(self):
        # After bootloader_menu_config() loads platform.conf, nothing may add
        # another exit trap. The hook's trap must be the newest one: it then
        # runs first, still sees the install's exit status, and its warning is
        # printed last.
        text = DEFAULT_PLATFORM_CONF.read_text()
        body = text[text.index("bootloader_menu_config()"):]
        source = body.index(". ./platform.conf")
        self.assertNotIn("trap_push", body[source:])

    def test_build_ships_this_platform_conf(self):
        # The build must put this file into the .bin as installer/platform.conf:
        # build_image.sh hands platform/<target>/platform.conf to onie-mk-demo.sh,
        # which copies it in. A platform_arm64.conf next to it would be used
        # instead, so none may exist.
        self.assertIn("platform/$TARGET_MACHINE/platform.conf", BUILD_IMAGE_SH.read_text())
        self.assertRegex(ONIE_MK_DEMO.read_text(), r"cp \$platform_conf \S+/platform\.conf")
        # build_image.sh prefers platform_<arch>.conf over platform.conf.
        self.assertFalse((PLATFORM_CONF.parent / "platform_arm64.conf").exists())


class PlatformConfBehaviour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DASH:
            line = "=" * 70
            print("\n%s\nDASH NOT DETECTED: every PlatformConfBehaviour test fails.\n%s\n%s"
                  % (line, NO_DASH_MESSAGE, line), file=sys.stderr)

    def setUp(self):
        if not DASH:
            self.fail(NO_DASH_MESSAGE)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.bin = root / "bin"
        self.bin.mkdir()
        self.log = root / "log"
        self.log.mkdir()
        self.image_root = root / "image_root"
        self.demo_mnt = root / "host"
        self.image_dir = "image-test"
        (self.demo_mnt / self.image_dir).mkdir(parents=True)
        (self.demo_mnt / self.image_dir / "fs.squashfs").write_text("squashfs")
        self.bios = root / "bios_version"
        self.bios.write_text("4.14.0.14094\n")
        # The hook reads the BIOS version from sysfs; point a copy at a test file.
        self.conf = root / "platform.conf"
        text = PLATFORM_CONF.read_text()
        self.assertIn('BF_BIOS_VERSION_FILE="%s"' % BIOS_FILE, text)
        self.conf.write_text(text.replace('BF_BIOS_VERSION_FILE="%s"' % BIOS_FILE,
                                          'BF_BIOS_VERSION_FILE="%s"' % self.bios))
        self.write_image("4.14.0-14161")
        self.stub("bfrec", 'echo "$@" >> "$LOG_DIR/bfrec.args"\n'
                           'cp "$2" "$LOG_DIR/capsule.copy"\n'
                           'echo "bfrec output line"\n'
                           'exit "${STUB_EXIT_CODE:-0}"')
        self.stub("logger", 'echo "$@" >> "$LOG_DIR/logger"')
        self.stub("mount", 'for last; do :; done\n'
                           'echo "$last" >> "$LOG_DIR/mounts"\n'
                           'cp -a "$IMAGE_ROOT/." "$last"')
        # Like a real unmount, leave the mount point empty.
        self.stub("umount", 'echo "$1" >> "$LOG_DIR/umount.args"\n'
                            'find "$1" -mindepth 1 -delete')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def write_image(self, version, capsule=True):
        shutil.rmtree(self.image_root, ignore_errors=True)
        status = self.image_root / "var/lib/dpkg/status"
        status.parent.mkdir(parents=True)
        if version is None:
            status.write_text("Package: other\nVersion: 1.0\n\n")
            return
        if capsule:
            cap = self.image_root / CAPSULE.lstrip("/")
            cap.parent.mkdir(parents=True)
            cap.write_text("capsule " + version)
        status.write_text("Package: other\nVersion: 1.0\n\n"
                          "Package: mlxbf-bootimages\nStatus: install ok installed\n"
                          "Version: %s\n\n" % version)

    def install(self, install_env="sonic", unpacked=True, second_source=True,
                extra_sources=0, fail_after=False, env=None, expect_rc=0):
        """Mimic install.sh: source platform.conf early, unpack, source it again, exit.

        install_env:   what install.sh detected: "sonic" (sonic-installer, the only
                       mode where the hook acts), "onie" (ONIE install) or "build"
                       (the build host writing a raw disk image). A BFB install does
                       not use install.sh at all.
        unpacked:      set demo_mnt and image_dir, as install.sh does once the new
                       image is unpacked.
        second_source: source platform.conf again, as bootloader_menu_config() does.
        extra_sources: source it this many more times after that.
        fail_after:    make the install itself fail after the hook has run.
        env:           extra environment, for example STUB_EXIT_CODE for the bfrec stub.
        expect_rc:     the exit code the script must end with.
        Returns what the script printed on stdout.
        """
        # Like install.sh, the script runs under dash with "set -e" and the real
        # trap_push helper, sets FILESYSTEM_SQUASHFS as onie-image.conf does, and
        # sources platform.conf once before the image is unpacked.
        script = [trap_push_helper(), "set -e", "install_env=%s" % install_env,
                  "FILESYSTEM_SQUASHFS=fs.squashfs", ". %s" % self.conf]
        if unpacked:
            # install.sh sets these once the new image is on disk.
            script += ["demo_mnt=%s" % self.demo_mnt, "image_dir=%s" % self.image_dir]
        if second_source:
            # After the image is unpacked, sourcing platform.conf should stage the
            # capsule the first time only. Any extra sources check this: it is a
            # defensive measure in platform.conf in case the installer sources it
            # more than once.
            script += [". %s" % self.conf] * (1 + extra_sources)
        if fail_after:
            # Under "set -e" a failing command ends the install with exit code 1.
            script.append("false")
        script.append("exit 0")
        # The stubs come first on PATH. They write their logs to LOG_DIR, and the
        # mount stub copies IMAGE_ROOT into the mount point.
        full_env = dict(os.environ, PATH="%s:%s" % (self.bin, os.environ["PATH"]),
                        LOG_DIR=str(self.log), IMAGE_ROOT=str(self.image_root))
        full_env.update(env or {})
        result = subprocess.run([DASH, "-c", "\n".join(script)], env=full_env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, expect_rc, result.stdout + result.stderr)
        return result.stdout

    def log_lines(self, name):
        path = self.log / name
        return path.read_text().splitlines() if path.exists() else []

    def assert_warning_last(self, out, reason, bios, new):
        self.assertIn(WARNING, out)
        self.assertIn("\n  %s\n" % reason, out)
        self.assertIn("Running BIOS: %s    Version in the new image: %s" % (bios, new), out)
        self.assertIn("Do NOT run bfrec now", out)
        self.assertIn("dpkg-query -W -f='${Version}\\n' mlxbf-bootimages", out)
        self.assertIn("sudo bfrec --capsule " + CAPSULE, out)
        self.assertIn("cat " + BIOS_FILE, out)
        self.assertTrue(out.rstrip().endswith("=" * 80), out)
        self.assertIn("was NOT updated: " + reason, "\n".join(self.log_lines("logger")))

    def assert_cleaned_up(self):
        mounts = self.log_lines("mounts")
        self.assertEqual(self.log_lines("umount.args"), mounts)
        for mnt in mounts:
            self.assertFalse(os.path.exists(mnt), mnt)

    def test_stages_a_newer_capsule(self):
        out = self.install()
        calls = self.log_lines("bfrec.args")
        self.assertEqual(len(calls), 1)
        self.assertRegex(calls[0], r"^--capsule \S+/boot_update2\.cap$")
        self.assertEqual((self.log / "capsule.copy").read_text(), "capsule 4.14.0-14161")
        self.assertIn("BlueField boot firmware (ATF/UEFI) update staged: "
                      "4.14.0.14094 -> 4.14.0.14161.", out)
        self.assertIn("applied at the next DPU reboot", out)
        self.assertNotIn("WARNING", out)
        self.assert_cleaned_up()

    def test_note_when_the_install_fails_after_staging(self):
        # sonic-installer deletes the new image when the install fails, but the
        # capsule that was already staged is still applied at the next reboot.
        out = self.install(fail_after=True, expect_rc=1)
        self.assertEqual(len(self.log_lines("bfrec.args")), 1)
        note = ("NOTE: The image install failed, but the BlueField boot firmware (ATF/UEFI) "
                "4.14.0.14161 from that image is still staged and is applied at the next "
                "DPU reboot.")
        self.assertTrue(out.rstrip().endswith(note), out)
        self.assertIn(note, "\n".join(self.log_lines("logger")))
        self.assertNotIn("NOTE:", self.install())

    def test_runs_once_even_if_sourced_again(self):
        # Sourcing platform.conf again after the image is unpacked must not stage
        # the capsule a second time.
        self.install(extra_sources=2)
        self.assertEqual(len(self.log_lines("bfrec.args")), 1)

    def test_same_version_is_left_alone(self):
        self.bios.write_text("4.14.0.14161\n")
        out = self.install()
        self.assertEqual(self.log_lines("bfrec.args"), [])
        self.assertIn("is already at 4.14.0.14161, the version in the new image, "
                      "so nothing was staged.", out)
        self.assertIn("Did not check whether an earlier install staged a capsule "
                      "for the next reboot.", out)
        self.assertNotIn("WARNING", out)
        self.assert_cleaned_up()

    def test_newer_bios_is_downgraded_to_the_image_version(self):
        self.bios.write_text("4.99.0.1\n")
        out = self.install()
        self.assertEqual(len(self.log_lines("bfrec.args")), 1)
        self.assertIn("update staged: 4.99.0.1 -> 4.14.0.14161.", out)
        self.assertNotIn("WARNING", out)

    def test_image_without_boot_firmware_is_an_error(self):
        cases = ((None, True, "the new image has no mlxbf-bootimages package"),
                 ("4.14.0-14161", False, "the new image has no " + CAPSULE))
        for version, capsule, reason in cases:
            with self.subTest(reason=reason):
                shutil.rmtree(self.log)
                self.log.mkdir()
                self.write_image(version, capsule)
                out = self.install()
                self.assertEqual(self.log_lines("bfrec.args"), [])
                self.assertIn("update failed: %s." % reason, out)
                self.assertIn(ERROR, out)
                self.assertIn("\n  %s\n" % reason, out)
                self.assertIn("The DPU keeps its current boot firmware: 4.14.0.14094", out)
                self.assertIn("Installing this image again will not fix this.", out)
                # The repair steps cannot help when the image has no firmware.
                self.assertNotIn("WARNING", out)
                self.assertNotIn("bfrec --capsule", out)
                self.assertTrue(out.rstrip().endswith("=" * 80), out)
                self.assertIn("was NOT updated: " + reason, "\n".join(self.log_lines("logger")))
                self.assert_cleaned_up()

    def test_skip_variable_turns_the_update_off(self):
        out = self.install(env={"SKIP_BIOS_CAPSULE_UPDATE": "true"})
        self.assertEqual(self.log_lines("bfrec.args"), [])
        self.assertIn("SKIP_BIOS_CAPSULE_UPDATE is set", out)
        self.assertNotIn("WARNING", out)

    def test_bfrec_failure_warns_last_and_the_install_succeeds(self):
        out = self.install(env={"STUB_EXIT_CODE": "3"})
        self.assertIn("  bfrec: bfrec output line", out)
        self.assert_warning_last(out, "bfrec failed (rc 3)", "4.14.0.14094", "4.14.0.14161")
        self.assertIn("expect 4.14.0-14161", out)
        self.assert_cleaned_up()

    def test_no_warning_when_the_install_itself_fails(self):
        out = self.install(env={"STUB_EXIT_CODE": "3"}, fail_after=True, expect_rc=1)
        self.assertIn("update failed: bfrec failed (rc 3).", out)
        self.assertNotIn("WARNING", out)

    def test_mount_failure_warns(self):
        self.stub("mount", 'for last; do :; done\necho "$last" >> "$LOG_DIR/mounts"\n'
                           'echo "mount output line" >&2\nexit 32')
        out = self.install()
        self.assertEqual(self.log_lines("bfrec.args"), [])
        # mount's own error output is shown, as bfrec's is.
        self.assertIn("  mount: mount output line", out)
        self.assert_warning_last(out, "cannot mount the new image", "4.14.0.14094", "unknown")
        self.assertIn("expect the BFSOC version in /etc/mlnx/component-versions", out)
        for mnt in self.log_lines("mounts"):
            self.assertFalse(os.path.exists(mnt), mnt)

    def test_unreadable_or_unexpected_bios_version_warns(self):
        # A good BIOS version looks like "4.14.0.14094": the hook accepts a value
        # that starts with a digit and has a dot followed by a digit. Anything
        # else counts as unreadable: an empty value (file missing or empty), text
        # before the number, or a "v" prefix. The hook then warns and does not
        # stage, instead of guessing. The check is loose: a value that passes it
        # but has another format just does not match the image version, so the
        # capsule is staged again, which is harmless.
        for bios in ("", "BlueField 4.14", "v4.14.0"):
            with self.subTest(bios=bios):
                shutil.rmtree(self.log)
                self.log.mkdir()
                self.bios.write_text(bios + "\n")
                out = self.install()
                self.assertEqual(self.log_lines("bfrec.args"), [])
                self.assertIn(WARNING, out)
                self.assertIn("\n  cannot read the running BIOS version\n", out)

    def test_failing_logger_does_not_fail_the_install(self):
        self.stub("logger", "exit 1")
        self.install(env={"STUB_EXIT_CODE": "3"})

    def test_nothing_happens_before_the_image_is_unpacked(self):
        # Sourcing platform.conf must do nothing until the new image is unpacked.
        # install.sh sources it once early, before image_dir is set; only a source
        # after unpacking may act. The first call sources it early only; the second
        # also sources it again, but still without image_dir set.
        self.assertEqual(self.install(unpacked=False, second_source=False), "")
        self.assertEqual(self.install(unpacked=False), "")

    def test_other_install_environments_are_left_alone(self):
        for install_env in ("onie", "build"):
            with self.subTest(install_env=install_env):
                self.assertEqual(self.install(install_env=install_env), "")
                self.assertEqual(self.log_lines("bfrec.args"), [])


if __name__ == "__main__":
    unittest.main()
