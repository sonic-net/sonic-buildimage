"""Render the complete installer template from the real Make export recipe."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]


class FinalImageTemplateTest(unittest.TestCase):
    def render(self, settings="", arguments=()):
        source = (ROOT / "slave.mk").read_text()
        end = source.index('\n\tj2 -f env files/initramfs-tools/union-mount.j2')
        start = source.rindex('\n\texport debs_path="$(IMAGE_DISTRO_DEBS_PATH)"', 0, end) + 1
        # Keep the production exports, including their Make functions and
        # continuations. Omit package prerequisites and service-file generation;
        # no installer command or generated shell script is executed.
        exports = []
        lines = iter(source[start:end].splitlines(keepends=True))
        for line in lines:
            if line.startswith("\texport "):
                statement = line
                while line.rstrip().endswith("\\"):
                    line = next(lines)
                    statement += line
                exports.append(statement)
        globals_ = re.findall(
            r'^export (?:CONFIGURED_ARCH|SONIC_ROUTING_STACK|DEFAULT_CONTAINER_REGISTRY)\n',
            source, re.M)
        self.assertEqual(len(globals_), 3)
        self.assertGreater(len(exports), 60)
        with tempfile.TemporaryDirectory(prefix="final-image-template-") as directory:
            directory = Path(directory)
            renderer = directory / "render.py"
            renderer.write_text('''import json, os, pathlib, sys
from jinja2 import Environment, FileSystemLoader, StrictUndefined
root = pathlib.Path(sys.argv[1])
environment = Environment(loader=FileSystemLoader(root), undefined=StrictUndefined)
rendered = environment.get_template("files/build_templates/sonic_debian_extension.j2").render(os.environ)
pathlib.Path("rendered.sh").write_text(rendered)
pathlib.Path("flags.json").write_text(json.dumps({
    name: os.environ[name] for name in ("ENABLE_MULTIDB", "ENABLE_VRF_STRICT", "enable_multidb")
}))
''')
            (directory / "Makefile").write_text('''SHELL := /bin/bash
.SHELLFLAGS := -eu -c
.ONESHELL:
TARGET_PATH := target
IMAGE_DISTRO_DEBS_PATH := target/debs/trixie
PYTHON_DEBS_PATH := target/python-debs
PYTHON_WHEELS_PATH := target/python-wheels
FILES_PATH := target/files
CONFIGURED_PLATFORM := vs
CONFIGURED_ARCH := amd64
SONIC_ROUTING_STACK := frr
DEFAULT_CONTAINER_REGISTRY :=
KVERSION := 6.12.41+deb13-sonic-amd64
SECURE_UPGRADE_PROD_SIGNING_TOOL := fixture-signing-tool
SONIC_CONFIG_ENGINE_PY3 := sonic_config_engine.whl
sonic-vs.bin_INSTALLS := fixture.deb
sonic-vs.bin_PYTHON_WHEELS := fixture.whl
sonic-vs.bin_DOCKERS := docker-orchagent.gz docker-orchagent-dbg.gz
sonic-vs.bin_LAZY_INSTALLS := lazy.deb
lazy.deb_PLATFORM := fixture-device
sonic-vs.bin_LAZY_BUILD_INSTALLS := lazy-build.deb
lazy-build.deb_MACHINE := fixture-machine
docker-orchagent.gz_PACKAGE_NAME := swss
docker-orchagent.gz_PATH := dockers/docker-orchagent
docker-orchagent.gz_CONTAINER_NAME := swss
docker-orchagent.gz_VERSION := 1
docker-orchagent.gz_BASE_IMAGE_FILES := fixture.conf:etc/fixture.conf
SERVICES := swss.service swss@.service
''' + ''.join(globals_) + f'include {ROOT / "rules/system-health.mk"}\n' + settings +
                '\ntarget/%:\n' + ''.join(exports) +
                f'\t{sys.executable} {renderer} {ROOT}\n')
            # Do not inherit wrapper flags or ambient build settings: GNU Make
            # must provide the child environment itself, even for empty values.
            result = subprocess.run(
                ["make", "--no-print-directory", "-f", "Makefile", "target/sonic-vs.bin", *arguments],
                cwd=directory, env={"PATH": os.defpath, "LC_ALL": "C"},
                text=True, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rendered = (directory / "rendered.sh").read_text()
            syntax = subprocess.run(["bash", "-n", "rendered.sh"], cwd=directory,
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(syntax.returncode, 0, syntax.stderr)
            return rendered, json.loads((directory / "flags.json").read_text())

    def test_default_empty_flags_render_complete_template(self):
        rendered, flags = self.render()
        self.assertEqual(flags, {"ENABLE_MULTIDB": "", "ENABLE_VRF_STRICT": "", "enable_multidb": ""})
        self.assertNotIn('touch $FILESYSTEM_ROOT_ETC_SONIC/enable_multidb', rendered)
        self.assertNotIn('systemctl enable set-vrf-strict-mode', rendered)
        self.assertIn('install_pip_package target/python-wheels/sonic_config_engine.whl', rendered)
        self.assertIn('docker-orchagent-dbg.gz', rendered)

    def test_configured_host_contains_packages_and_defers_image_registration_and_fips(self):
        rendered, _ = self.render("FIPS_BASEIMAGE_PYTHON_INSTALLERS := python-fips.deb\n")
        setup, final = rendered.split("fi # host package and configuration setup", 1)
        self.assertIn("if [[ $host_phase != finish-host ]]; then", setup)
        self.assertIn("install_deb_package target/debs/trixie/fixture.deb", setup)
        self.assertIn("install_pip_package target/python-wheels/sonic_config_engine.whl", setup)
        self.assertNotIn("SONIC_IMAGE_VERSION", setup)
        self.assertNotIn("docker-image-inventory.json", setup)
        self.assertRegex(final, r"if \[\[ \$host_phase == configure-host \]\]; then\s+purge_host_build_packages\s+exit 0\s+fi")
        self.assertRegex(final, r"if \[\[ \$host_phase == all \]\]; then\s+purge_host_build_packages\s+fi")
        self.assertLess(final.index("exit 0"), final.index("docker-image-inventory.json"))
        fips_install = final.index("install_deb_package target/debs/trixie/python-fips.deb")
        self.assertLess(final.index("docker-image-inventory.json"), fips_install)
        self.assertLess(final.index("if [[ $host_phase == all ]]; then"), fips_install)
        self.assertLess(fips_install, final.index("apt-mark unhold"))

    def test_finish_host_waits_for_its_private_docker_daemon(self):
        """Restoring a configured host skips the package setup that usually overlaps Docker startup."""
        rendered, _ = self.render()
        wait = rendered.index("< scripts/wait_for_docker.sh")
        self.assertLess(rendered.index("$DOCKER_CTL_SCRIPT start"), wait)
        self.assertLess(wait, rendered.index("chroot $FILESYSTEM_ROOT docker info"))
        guard = rendered.rindex("if [[ $host_phase == finish-host ]]; then", 0, wait)
        self.assertIn('DOCKER_HOST="$DOCKER_HOST" chroot "$FILESYSTEM_ROOT"', rendered[guard:wait])
        self.assertIn("timeout 90 bash -s -- 60", rendered[guard:wait])

    def test_make_settings_and_command_line_overrides(self):
        # File assignments do not automatically export their values, unlike
        # Make command-line assignments; this detects a missing recipe export.
        for value in ("y", "n", ""):
            with self.subTest(value=value):
                rendered, flags = self.render(f'ENABLE_MULTIDB := {value}\nENABLE_VRF_STRICT := {value}\n')
                self.assertEqual(set(flags.values()), {value})
                self.assertEqual('touch $FILESYSTEM_ROOT_ETC_SONIC/enable_multidb' in rendered, value == "y")
                self.assertEqual('systemctl enable set-vrf-strict-mode' in rendered, value == "y")
        rendered, flags = self.render('ENABLE_MULTIDB := y\nENABLE_VRF_STRICT := y\n',
                                      ("ENABLE_MULTIDB=n", "ENABLE_VRF_STRICT="))
        self.assertEqual(flags, {"ENABLE_MULTIDB": "n", "ENABLE_VRF_STRICT": "", "enable_multidb": "n"})
        self.assertNotIn('systemctl enable set-vrf-strict-mode', rendered)

    def test_optional_vs_feature_branches_render(self):
        rendered, _ = self.render('''ENABLE_ZTP := y
INCLUDE_SYSTEM_EVENTD := y
INCLUDE_SYSTEM_OTEL := y
INCLUDE_BOOTCHART := y
ENABLE_BOOTCHART := y
INCLUDE_KUBERNETES := y
INCLUDE_KUBERNETES_MASTER := y
DEFAULT_CONTAINER_REGISTRY := fixture.example
ENABLE_MULTIDB := y
ENABLE_VRF_STRICT := y
''')
        self.assertIn('systemctl enable kubelet.service', rendered)
        self.assertIn('systemctl enable set-vrf-strict-mode', rendered)


if __name__ == "__main__":
    unittest.main()
