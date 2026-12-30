"""Check the Make configurations and GitHub handoff for Azure's non-VS-disk inputs."""

import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tools/bazel/ci/build_azure_test_inputs.sh"
SHA = "7" * 40


class AzureTestInputsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        tools = self.workspace / "bin"
        tools.mkdir()
        git = tools / "git"
        git.write_text('#!/bin/sh\n[ "$*" = "rev-parse HEAD" ] && echo "$ACTUAL_SHA"\n')
        git.chmod(0o755)
        make = tools / "make"
        make.write_text("""#!/usr/bin/env python3
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys

args = sys.argv[1:]
with Path('make.log').open('a') as log:
    print(json.dumps(args), file=log)
if 'sonic-slave-run' in args and os.getenv('FAIL_BAZEL_DOWNLOAD'):
    sys.exit('Pinned Bazel download failed')
if 'configure' in args:
    Path('.platform').write_text('vpp')
    Path('.arch').write_text('amd64')
for arg in args:
    if arg.startswith('target/'):
        path = Path(arg)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(gzip.compress(arg.encode()))
        if arg == 'target/sonic-vpp.bin':
            # Make records the FRR archive it selected alongside the ONIE installer.
            Path('target/sonic-vpp.bin.dockers').write_text('target/docker-fpm-frr.gz\\n')
            Path('manifest.json').write_text('[{"Config":"config.json"}]')
            Path('config.json').write_text('{"rootfs":{"type":"layers","diff_ids":[]}}')
            subprocess.run(['tar', 'czf', 'target/docker-fpm-frr.gz', 'manifest.json', 'config.json'], check=True)
""")
        make.chmod(0o755)
        bazel = tools / "bazel"
        bazel.write_text("""#!/usr/bin/env python3
import gzip
import json
from pathlib import Path
import sys

target = "//tools/bazel/image/vpp:sonic-vpp.img.gz"
assert target in sys.argv and "build" in sys.argv
installer = Path("target/sonic-vpp.bin")
assert installer.is_file()
disk = Path("sonic-vpp.img.gz").resolve()
disk.write_bytes(gzip.compress(installer.read_bytes()))
events, = (arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--build_event_json_file="))
files = {"name": "default", "inlineFiles": [{"uri": disk.as_uri()}]}
Path(events).write_text(json.dumps({"id": {"targetCompleted": {"label": target}},
                                   "completed": {"success": True, "outputGroup": [files]}}))
""")
        bazel.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{tools}:{os.environ['PATH']}", GITHUB_SHA=SHA, ACTUAL_SHA=SHA,
                        SONIC_CI_CONTAINER_LABEL="test=job", PYTHONPATH=str(ROOT), BAZEL=str(bazel),
                        SONIC_BAZEL_CACHE_SOURCE=str(self.workspace))

    def invoke(self, platform, **env):
        return subprocess.run(["bash", str(SCRIPT), platform], cwd=self.workspace,
                              env=dict(self.env, **env), capture_output=True, text=True)

    def invocations(self):
        return [json.loads(line) for line in (self.workspace / "make.log").read_text().splitlines()]

    def test_companion_build_uses_existing_vs_platform_and_a_separate_native_make_invocation(self):
        (self.workspace / ".platform").write_text("vs")
        (self.workspace / ".arch").write_text("amd64")
        stale = self.workspace / "target/debs/bookworm/libsairedis_1.0.0_amd64.deb"
        stale.parent.mkdir(parents=True)
        stale.write_bytes(b"installer DASH profile")
        result = self.invoke("vs")
        self.assertEqual(result.returncode, 0, result.stderr)
        call, = self.invocations()
        self.assertEqual([arg for arg in call if arg.startswith("target/")],
                         ["target/docker-sonic-vs.gz", "target/docker-ptf.gz"])
        self.assertIn("INCLUDE_PTF=y", call)
        self.assertFalse(stale.exists())

    def test_vpp_configures_its_own_platform_and_builds_the_runtime_image_on_the_tested_revision(self):
        result = self.invoke("vpp")
        self.assertEqual(result.returncode, 0, result.stderr)
        configure, build = self.invocations()
        self.assertIn("PLATFORM=vpp", configure)
        self.assertIn("PLATFORM_ARCH=amd64", configure)
        self.assertIn("SONIC_BUILDER_EXTRA_CMDLINE=--label test=job", build)
        output = "target/sonic-vpp.img.gz"
        installer = "target/sonic-vpp.bin"
        self.assertEqual([arg for arg in build if arg.startswith("target/")], [installer])
        self.assertEqual(gzip.decompress((self.workspace / output).read_bytes()),
                         (self.workspace / installer).read_bytes())

    def test_vpp_stops_on_a_failed_cold_bazel_download_before_building_the_installer(self):
        result = self.invoke("vpp", BAZEL="bazel", FAIL_BAZEL_DOWNLOAD="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Pinned Bazel download failed", result.stderr)
        configure, bootstrap = self.invocations()
        self.assertIn("configure", configure)
        self.assertIn("BLDENV=trixie", bootstrap)
        self.assertIn("sonic-slave-run", bootstrap)
        command, = [arg for arg in bootstrap if arg.startswith("SONIC_RUN_CMDS=")]
        self.assertRegex(command, r"^SONIC_RUN_CMDS=BAZELISK_VERIFY_SHA256=[a-f0-9]{64} bazel --version$")

    def test_revision_mismatch_stops_before_make(self):
        self.assertNotEqual(self.invoke("vpp", ACTUAL_SHA="e" * 40).returncode, 0)
        self.assertFalse((self.workspace / "make.log").exists())

    def test_each_producer_uploads_its_named_gzip_directly_and_exports_its_identity(self):
        jobs = yaml.safe_load((ROOT / ".github/workflows/bazel-oci.yml").read_text())["jobs"]
        for job_id, key, name in [
            ("vs_container", "csonic", "docker-sonic-vs.gz"),
            ("vs_container", "ptf", "docker-ptf.gz"),
            ("vpp_test_disk", "vpp", "sonic-vpp.img.gz"),
        ]:
            with self.subTest(name=name):
                job = jobs[job_id]
                step, = (s for s in job["steps"] if s.get("id") == key + "_upload")
                self.assertIs(step["with"]["archive"], False)
                self.assertIs(step["with"]["overwrite"], True)
                self.assertEqual(step["with"]["name"], name)
                self.assertEqual(step["with"]["if-no-files-found"], "error")
                self.assertTrue(step["with"]["path"].endswith("/target/" + name))
                for suffix, output in [("id", "artifact-id"), ("digest", "artifact-digest")]:
                    self.assertEqual(job["outputs"][key + "_" + suffix],
                                     "${{ steps." + key + "_upload.outputs." + output + " }}")
        self.assertIn("needs.checks.outputs.azure_test_images == '1'", jobs["vpp_test_disk"]["if"])
        self.assertIn("!inputs.skip_vs", jobs["vpp_test_disk"]["if"])


if __name__ == "__main__":
    unittest.main()
