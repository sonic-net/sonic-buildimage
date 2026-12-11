#!/usr/bin/env python3
"""Check that the cache-only build keeps installer inputs but skips images."""

from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]

# The rootfs and installer rules have the same shape as in slave.mk.
FIXTURE = """\
.SECONDEXPANSION:
TARGET_PATH := target
SONIC_INSTALLERS := sonic-test.bin
SONIC_RFS_TARGETS := sonic-test.bin__test__rfs.squashfs
sonic-test.bin_DEPENDS := tool.deb
sonic-test.bin_INSTALLS := package.deb
sonic-test.bin_DOCKERS := docker-test.gz
sonic-test.bin_RFS_DEPENDS := $(SONIC_RFS_TARGETS)

$(TARGET_PATH)/%.deb:
\t@echo built $@ >> log
$(TARGET_PATH)/%.gz:
\t@echo built $@ >> log
$(TARGET_PATH)/%-install: $(TARGET_PATH)/%
\t@echo installed $< >> log
$(addprefix $(TARGET_PATH)/, $(SONIC_RFS_TARGETS)) : $(TARGET_PATH)/% : $(TARGET_PATH)/kernel.deb
\t@echo assembled $@ >> log
$(addprefix $(TARGET_PATH)/, $(SONIC_INSTALLERS)) : $(TARGET_PATH)/% : \\
        $$(addsuffix -install,$$(addprefix $(TARGET_PATH)/,$$($$*_DEPENDS))) \\
        $$(addprefix $(TARGET_PATH)/,$$($$*_INSTALLS) $$($$*_DOCKERS) $$($$*_RFS_DEPENDS))
\t@echo assembled $@ >> log
"""


class CacheOnlyBuildTest(unittest.TestCase):
    def build(self, *makefiles):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "slave.mk").write_text(FIXTURE)
            command = ["make", "--no-print-directory", "-f", "slave.mk"]
            command += [f"--file={makefile}" for makefile in makefiles]
            result = subprocess.run(command + ["target/sonic-test.bin"], cwd=directory,
                                    capture_output=True, text=True, check=True)
            return sorted(Path(directory, "log").read_text().splitlines()), result.stdout

    def test_cache_only_build_keeps_inputs_and_skips_images(self):
        inputs = ["built target/docker-test.gz", "built target/kernel.deb",
                  "built target/package.deb", "built target/tool.deb",
                  "installed target/tool.deb"]
        full, _ = self.build()
        cache_only, output = self.build(ROOT / ".azure-pipelines" / "cache-only.mk")
        self.assertEqual(full, sorted(inputs + [
            "assembled target/sonic-test.bin",
            "assembled target/sonic-test.bin__test__rfs.squashfs",
        ]))
        self.assertEqual(cache_only, inputs)
        self.assertIn("Cache-only build: skip assembling target/sonic-test.bin\n", output)

    def test_cache_only_mk_requires_slave_mk_first(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "slave.mk").write_text(FIXTURE)
            command = ["make", "--no-print-directory",
                       f"--file={ROOT / '.azure-pipelines' / 'cache-only.mk'}",
                       "-f", "slave.mk", "target/sonic-test.bin"]
            result = subprocess.run(command, cwd=directory, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cache-only.mk must be loaded after slave.mk", result.stderr)

    def test_slave_mk_never_loads_skipped_targets_from_cache(self):
        # cache-only.mk replaces only recipes. That is safe while these stay
        # static pattern rules and no build loads their outputs from cache.
        slave = (ROOT / "slave.mk").read_text()
        for targets, command in (("SONIC_RFS_TARGETS", "build_debian.sh"),
                                 ("SONIC_INSTALLERS", "build_image.sh")):
            rule = rf"^\$\(addprefix \$\(TARGET_PATH\)/, \$\({targets}\)\) : \$\(TARGET_PATH\)/% :"
            header = re.search(rule, slave, re.MULTILINE)
            self.assertIsNotNone(header, targets)
            recipe = slave[header.end():slave.index("$(FOOTER)", header.end())]
            self.assertIn(command, recipe)
            self.assertNotRegex(recipe, re.compile(r"^\t[^#\n]*LOAD_CACHE", re.MULTILINE))


if __name__ == "__main__":
    unittest.main()
