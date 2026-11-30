#!/usr/bin/env python3
"""Verify that the security backport preserves the rest of the owning package."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent


def inventory(data):
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        return {
            entry.name.removeprefix("./"): (
                entry.type, entry.mode, entry.uid, entry.gid, entry.linkname,
                hashlib.sha256(archive.extractfile(entry).read()).hexdigest()
                if entry.isfile() else None,
            )
            for entry in archive
        }


class RebuildTests(unittest.TestCase):
    def command(self, suite, original, output, *extra):
        return [
            sys.executable, str(ROOT / "rebuild.py"),
            "--suite", suite, "--input", str(original), "--output", str(output),
            "--dpkg-deb", OPTIONS.dpkg_deb, "--patch-tool", OPTIONS.patch_tool,
            "--dpkg", OPTIONS.dpkg,
            "--perl", OPTIONS.perl, *map(str, extra),
        ]

    def execute(self, command):
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_preserved_payload_and_reproducibility(self):
        manifest = json.loads((ROOT / "packages.json").read_text())
        for suite, original in INPUTS.items():
            with self.subTest(suite=suite), tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                output, runtime, control = work / "first.deb", work / "runtime.tar", work / "control"
                control_tar = work / "control.tar"
                self.execute(self.command(suite, original, output,
                                          "--runtime", runtime, "--control", control,
                                          "--control-tar", control_tar))
                info = manifest[suite]
                base = inventory(subprocess.check_output([OPTIONS.dpkg_deb, "--fsys-tarfile", original]))
                rebuilt = inventory(runtime.read_bytes())
                module = "usr/share/perl/" + info["perl_version"] + "/Archive/Tar.pm"
                self.assertNotEqual(base[module][-1], rebuilt[module][-1])
                for path, entry in base.items():
                    if path != module:
                        self.assertEqual(entry, rebuilt[path], path)
                receipt = "usr/share/sonic/security-backports/" + info["package"] + ".json"
                self.assertEqual(set(rebuilt) - set(base), {
                    "usr/share/sonic", "usr/share/sonic/security-backports", receipt,
                })
                self.assertIn("Version: " + info["version"] + "+sonic1\n", control.read_text())
                original_control = subprocess.check_output(
                    [OPTIONS.dpkg_deb, "--field", original], text=True,
                )
                normalize = lambda text: re.sub(
                    r"^(Version|Installed-Size|X-Sonic-Security-Backport):[^\n]*\n",
                    "", text, flags=re.MULTILINE,
                ).strip()
                self.assertEqual(normalize(original_control), normalize(control.read_text()))
                exported = subprocess.check_output([OPTIONS.dpkg_deb, "--fsys-tarfile", output])
                self.assertEqual(runtime.read_bytes(), exported)
                exported_control = subprocess.check_output([OPTIONS.dpkg_deb, "--ctrl-tarfile", output])
                self.assertEqual(control_tar.read_bytes(), exported_control)
                with tarfile.open(fileobj=io.BytesIO(exported)) as archive:
                    recorded = json.loads(archive.extractfile("./" + receipt).read())
                    module_bytes = archive.extractfile("./" + module).read()
                self.assertEqual(recorded["module_sha256"], hashlib.sha256(module_bytes).hexdigest())
                second = work / "second.deb"
                self.execute(self.command(suite, original, second))
                self.assertEqual(hashlib.sha256(output.read_bytes()).digest(),
                                 hashlib.sha256(second.read_bytes()).digest())

    def test_integrity_failure_preserves_existing_output(self):
        suite, original = next(iter(INPUTS.items()))
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            invalid, output = work / "invalid.deb", work / "output.deb"
            invalid.write_bytes(b"inert checksum-mismatch fixture\n")
            output.write_bytes(b"existing output\n")
            result = subprocess.run(self.command(suite, invalid, output),
                                    capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SHA256 differs", result.stderr)
            self.assertEqual(output.read_bytes(), b"existing output\n")

    def test_version_drift_fails_before_build(self):
        suite, original = next(iter(INPUTS.items()))
        info = json.loads((ROOT / "packages.json").read_text())[suite]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            versions, output = work / "versions", work / "output.deb"
            for contents in (info["package"] + "==new-vendor-version\n", "other-package==1\n"):
                with self.subTest(contents=contents):
                    versions.write_text(contents)
                    result = subprocess.run(
                        self.command(suite, original, output, "--versions", versions),
                        capture_output=True, text=True, timeout=30,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertRegex(result.stderr, "differs from version record|missing from")
                    self.assertFalse(output.exists())

    def test_base_control_drift_fails_before_build(self):
        suite, original = next(iter(INPUTS.items()))
        info = json.loads((ROOT / "packages.json").read_text())[suite]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            control, output = work / "control.tar", work / "output.deb"
            with tarfile.open(control, "w") as archive:
                data = ("Package: " + info["package"] + "\nVersion: " + info["version"] + "+future\n").encode()
                entry = tarfile.TarInfo("./control")
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
            result = subprocess.run(
                self.command(suite, original, output, "--base-control", control),
                capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("would downgrade base package", result.stderr)
            self.assertFalse(output.exists())

    def test_older_base_can_receive_stable_security_backport(self):
        suite, original = next(iter(INPUTS.items()))
        info = json.loads((ROOT / "packages.json").read_text())[suite]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            control, output = work / "control.tar", work / "output.deb"
            with tarfile.open(control, "w") as archive:
                version = info["version"].split("+", 1)[0]
                data = ("Package: " + info["package"] + "\nVersion: " + version + "\n").encode()
                entry = tarfile.TarInfo("./control")
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
            self.execute(self.command(suite, original, output, "--base-control", control))
            self.assertTrue(output.is_file())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", action="append", required=True, help="suite=base.deb")
    parser.add_argument("--dpkg-deb", default="dpkg-deb")
    parser.add_argument("--dpkg", default="dpkg")
    parser.add_argument("--patch-tool", default="patch")
    parser.add_argument("--perl", default="perl")
    OPTIONS, remaining = parser.parse_known_args()
    INPUTS = dict(value.split("=", 1) for value in OPTIONS.input)
    unittest.main(argv=[sys.argv[0], *remaining])
