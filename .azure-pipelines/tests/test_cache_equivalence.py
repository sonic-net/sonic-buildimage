import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
PIPELINE = yaml.safe_load(
    (ROOT / ".azure-pipelines/azure-pipelines-cache-equivalence.yml").read_text()
)
STEPS = yaml.safe_load(
    (ROOT / ".azure-pipelines/cache-equivalence-steps.yml").read_text()
)["steps"]


def script_named(prefix, steps=STEPS):
    return next(
        step["script"] for step in steps
        if step.get("displayName", "").startswith(prefix)
    )


class CacheEquivalenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.staging = self.root / "artifacts"
        self.staging.mkdir()
        self.cache = self.root / "cache" / "vs"
        self.cache.mkdir(parents=True)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        matrix = PIPELINE["stages"][0]["jobs"][0]["strategy"]["matrix"]["vs"]
        self.env = dict(
            os.environ,
            PATH=f"{self.bin}:{os.environ['PATH']}",
            TRACE=str(self.root / "make.jsonl"),
            **{name: str(value) for name, value in PIPELINE["variables"].items()},
            **{
                name.upper(): str(value)
                for name, value in matrix.items()
            },
        )
        self.install_command("make", """#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys
args = sys.argv[1:]
with open(os.environ["TRACE"], "a") as trace:
    trace.write(json.dumps({
        "args": args,
        "pull": os.environ.get("ENABLE_DOCKER_BASE_PULL"),
        "prebuilt": os.environ.get("SONIC_SLAVE_REQUIRE_PREBUILT"),
        "device_platform": os.environ.get("PLATFORM"),
        "mirror_snapshot": os.environ.get("MIRROR_SNAPSHOT"),
    }) + "\\n")
if "configure" in args and os.environ.get("EXPECTED_MIRROR_SNAPSHOT"):
    if os.environ.get("MIRROR_SNAPSHOT") != os.environ["EXPECTED_MIRROR_SNAPSHOT"]:
        sys.exit("prepared slave image unavailable for this mirror profile")
if "configure" in args and os.environ.get("FAIL_CONFIGURE"):
    sys.exit(1)
if "clean" in args:
    for path in (Path("target/build.log"), Path("target/sonic-vs.img.gz")):
        path.unlink(missing_ok=True)
if "target/sonic-vs.img.gz" in args:
    Path("target").mkdir(exist_ok=True)
    if not os.environ.get("MISSING_INSTALLER"):
        Path("target/sonic-vs.img.gz").write_text(os.environ.get("TREE", "A"))
    cached = "SONIC_DPKG_CACHE_METHOD=rcache" in args
    hit = cached and not os.environ.get("NO_CACHE_HITS")
    message = "[ CACHE::LOADED ] package.tgz\\n" if hit else "building\\n"
    Path("target/build.log").write_text(message)
""")
        self.install_command("docker", "#!/bin/bash\nexit 0\n")
        self.install_command("sudo", """#!/usr/bin/python3
import os
import subprocess
import sys
args = sys.argv[1:]
if args[0] != "-n":
    sys.exit("cache checks must use noninteractive sudo")
args = args[1:]
if args[:2] == ["test", "-d"]:
    if os.environ.get("PRIVILEGED_CACHE_EXISTS"):
        sys.exit(0)
    sys.exit(subprocess.run(args).returncode)
if args[0] == "stat":
    print(os.environ.get("CACHE_FILESYSTEM", "nfs"))
elif args[0] in ("namei", "findmnt"):
    print("privileged cache diagnostic: " + args[0])
elif args[0] == "modprobe":
    pass
else:
    sys.exit("unexpected privileged command: " + args[0])
""")
        helper = Path("tools/ci/runner/nfs_package_cache.sh")
        (self.root / helper).parent.mkdir(parents=True)
        (self.root / helper).write_text((ROOT / helper).read_text())

    def install_command(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o700)

    def run_script(self, script, **env):
        replacements = {
            "$(Build.ArtifactStagingDirectory)": str(self.staging),
            "$(buildPlatform)": "vs",
            "$(arch)": "amd64",
            "$(cacheNs)": "vs",
            "$(buildTarget)": "target/sonic-vs.img.gz",
            "$(cacheEquivalenceMakeJobs)": "4",
            "/nfs/dpkg_cache": str(self.cache.parent),
        }
        for macro, value in replacements.items():
            script = script.replace(macro, value)
        return subprocess.run(
            ["bash", "-e", "-s"], input=script, text=True,
            cwd=self.root, env=dict(self.env, **env),
            capture_output=True, timeout=30,
        )

    def prepare(self):
        result = self.run_script(script_named("Prepare build"))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_builds_use_prepared_environment_and_keep_no_cache_baseline(self):
        self.prepare()
        for tree in ("A", "B", "C"):
            result = self.run_script(script_named(f"Build {tree}"), TREE=tree)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                (self.staging / f"tree{tree}/target/sonic-vs.img.gz").read_text(),
                tree,
            )
        calls = [
            json.loads(line)
            for line in (self.root / "make.jsonl").read_text().splitlines()
        ]
        self.assertTrue(all(call["pull"] == "y" for call in calls))
        self.assertTrue(all(call["prebuilt"] == "y" for call in calls))
        builds = [
            call["args"] for call in calls
            if "target/sonic-vs.img.gz" in call["args"]
        ]
        for args in builds:
            self.assertFalse(any(
                arg.startswith("SONIC_BUILD_JOBS=") for arg in args
            ))
            self.assertIn(
                "SONIC_BUILD_VARS=SONIC_CONFIG_MAKE_JOBS=4", args
            )
        self.assertIn("SONIC_DPKG_CACHE_METHOD=none", builds[0])
        self.assertIn("SONIC_DPKG_CACHE_METHOD=none", builds[1])
        self.assertIn("SONIC_DPKG_CACHE_METHOD=rcache", builds[2])
        self.assertTrue((self.staging / "diagnostics/cache-hits.txt").stat().st_size)
        self.assertTrue(all(call["device_platform"] is None for call in calls))

    def test_missing_cache_fails_before_initialization(self):
        self.cache.rmdir()
        result = self.run_script(script_named("Prepare build"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cache namespace is unavailable", result.stdout)
        diagnostics = (
            self.staging / "diagnostics/cache-source.txt"
        ).read_text()
        self.assertIn(
            "missing or inaccessible to privileged host access", diagnostics
        )
        self.assertIn("privileged cache diagnostic: namei", diagnostics)
        self.assertIn("privileged cache diagnostic: findmnt", diagnostics)
        self.assertFalse((self.root / "make.jsonl").exists())

    def test_builds_match_prepared_slave_publisher_mirror_profile(self):
        publisher = yaml.safe_load(
            (ROOT / ".azure-pipelines/template-variables.yml").read_text()
        )["variables"]
        expected = publisher["MIRROR_SNAPSHOT"]
        self.prepare()
        for tree in ("A", "B", "C"):
            result = self.run_script(
                script_named(f"Build {tree}"),
                EXPECTED_MIRROR_SNAPSHOT=expected,
            )
            self.assertEqual(
                result.returncode, 0, result.stdout + result.stderr
            )
        calls = [
            json.loads(line)
            for line in (self.root / "make.jsonl").read_text().splitlines()
        ]
        self.assertTrue(all(
            call["mirror_snapshot"] == expected for call in calls
        ))

    @unittest.skipIf(os.geteuid() == 0, "requires a non-root runner")
    def test_runner_cannot_traverse_cache_but_daemon_can(self):
        self.cache.parent.chmod(0)
        self.addCleanup(self.cache.parent.chmod, 0o700)
        self.assertFalse(os.path.isdir(self.cache))
        self.assertFalse(os.access(self.cache, os.R_OK))
        for filesystem in ("nfs", "nfs4"):
            with self.subTest(filesystem=filesystem):
                result = self.run_script(
                    script_named("Prepare build"),
                    PRIVILEGED_CACHE_EXISTS="1", CACHE_FILESYSTEM=filesystem,
                )
                self.assertEqual(
                    result.returncode, 0, result.stdout + result.stderr
                )
                self.assertIn("Validated NFS package cache source", result.stdout)
                self.assertTrue((self.root / "make.jsonl").exists())

    def test_unresolved_or_local_cache_is_rejected(self):
        for filesystem in ("autofs", "ext2/ext3", "overlayfs"):
            with self.subTest(filesystem=filesystem):
                result = self.run_script(
                    script_named("Prepare build"), CACHE_FILESYSTEM=filesystem,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Package cache must be NFS-backed", result.stdout)
                self.assertIn(filesystem, result.stdout)
                self.assertFalse((self.root / "make.jsonl").exists())

    def test_failed_configure_does_not_snapshot_an_incomplete_build(self):
        result = self.run_script(script_named("Build A"), FAIL_CONFIGURE="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.staging / "treeA").exists())

    def test_missing_installer_is_not_accepted(self):
        result = self.run_script(script_named("Build A"), MISSING_INSTALLER="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.staging / "treeA").exists())

    def test_cached_build_with_no_hits_is_not_an_equivalence_proof(self):
        self.prepare()
        result = self.run_script(script_named("Build C"), NO_CACHE_HITS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("restored no cached packages", result.stdout)
        self.assertFalse((self.staging / "treeC").exists())

    def test_diagnostics_preserve_failure_logs_without_claiming_reports(self):
        self.install_command("docker", "#!/bin/bash\nexit 1\n")
        target = self.root / "target"
        target.mkdir()
        (target / "build.log").write_text("original failure")
        result = self.run_script(script_named("Collect build diagnostics"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (self.staging / "diagnostics/target/build.log").read_text(),
            "original failure",
        )
        self.assertIn("equivalence incomplete", result.stdout)
        self.assertNotIn("task.setvariable", result.stdout)
        for step in STEPS:
            if step.get("artifact", "").startswith(
                ("cache-equivalence-baseline-", "cache-equivalence-report-")
            ):
                self.assertIn("Ready']", step["condition"])
                self.assertNotEqual(step["condition"], "always()")

    def test_failed_comparison_report_is_still_publishable(self):
        report = self.staging / "report"
        report.mkdir()
        (report / "equivalence-report.json").write_text('{"status": "FAIL"}')
        result = self.run_script(script_named("Collect build diagnostics"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("variable=reportReady]true", result.stdout)
        self.assertNotIn("variable=baselineReady", result.stdout)

    def test_audit_runs_once_and_preserves_partial_failure_evidence(self):
        jobs = PIPELINE["stages"][0]["jobs"]
        audit_steps = next(
            job["steps"] for job in jobs if job["job"] == "cache_key_audit"
        )
        self.assertFalse(any(
            "audit_dep_completeness.sh" in step.get("script", "")
            for step in STEPS
        ))
        scripts = self.root / "scripts"
        scripts.mkdir()
        audit = scripts / "audit_dep_completeness.sh"
        audit.write_text(
            '#!/bin/bash\necho "audit diagnostics" >&2\n'
            'echo "${AUDIT_JSON:-[]}"\nexit "${AUDIT_STATUS:-0}"\n'
        )
        for payload, status in (("[]", "0"), ("[]", "1"), ("[", "137")):
            with self.subTest(payload=payload, status=status):
                result = self.run_script(
                    script_named("Audit dep", audit_steps),
                    AUDIT_JSON=payload, AUDIT_STATUS=status,
                )
                self.assertEqual(result.returncode == 0, status == "0")
                output = self.staging / "audit"
                self.assertIn("audit diagnostics", result.stdout)
                self.assertTrue((output / "audit_dep_completeness.txt").exists())
                if payload == "[]":
                    self.assertEqual(
                        json.loads(
                            (output / "audit_dep_completeness.json").read_text()
                        ),
                        [],
                    )
                    (output / "audit_dep_completeness.json").unlink()
                else:
                    self.assertTrue(
                        (output / "audit_dep_completeness.partial.json").exists()
                    )
                    self.assertFalse(
                        (output / "audit_dep_completeness.json").exists()
                    )


class PrebuiltSlaveTests(unittest.TestCase):
    def test_package_job_limit_reaches_the_inner_slave_make(self):
        source = (ROOT / "Makefile.work").read_text()
        instruction = "SONIC_BUILD_INSTRUCTION :=" + source.split(
            "SONIC_BUILD_INSTRUCTION :=", 1
        )[1].split("\n\n", 1)[0]
        forwarding = "\n".join(
            line for line in (ROOT / "Makefile").read_text().splitlines()
            if line.startswith("override SONIC_OVERRIDE_BUILD_VARS")
        )
        with tempfile.TemporaryDirectory() as directory:
            makefile = Path(directory) / "Makefile"
            makefile.write_text(
                "MAKE := printf '%s\\n'\n"
                f"{forwarding}\n{instruction}\n"
                "all:\n\t@$(SONIC_BUILD_INSTRUCTION)\n"
            )
            result = subprocess.run(
                ["/usr/bin/make", "-s", "-f", str(makefile),
                 "SONIC_BUILD_VARS=SONIC_CONFIG_MAKE_JOBS=4"],
                cwd=directory, env={"PATH": os.environ["PATH"]},
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(
                "SONIC_CONFIG_MAKE_JOBS=4", result.stdout.splitlines()
            )

    def test_missing_prebuilt_image_cannot_fall_back_to_local_build(self):
        source = (ROOT / "Makefile.work").read_text()
        recipe = "SONIC_SLAVE_BASE_BUILD = " + source.split(
            "else\nSONIC_SLAVE_BASE_BUILD = ", 1
        )[1].split("\nendif", 1)[0]
        for require, local, remote, expected in (
            ("y", False, False, "fail"),
            ("y", True, False, "local"),
            ("y", False, True, "pull"),
            ("", False, False, "build"),
        ):
            with self.subTest(require=require, local=local, remote=remote):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    makefile = root / "Makefile"
                    makefile.write_text(
                        "SHELL := /bin/bash\n"
                        f"SONIC_SLAVE_REQUIRE_PREBUILT := {require}\n"
                        f"DOCKER_SLAVE_BASE_INSPECT = {'true' if local else 'false'}\n"
                        f"DOCKER_SLAVE_BASE_PULL_REGISTRY = {'echo pull' if remote else 'false'}\n"
                        "PREPARE_DOCKER = echo prepare\n"
                        "DOCKER_SLAVE_BASE_BUILD = echo build\n"
                        "COLLECT_DOCKER = true\n"
                        "SLAVE_BASE_IMAGE = sonic-slave-bookworm\n"
                        "SLAVE_BASE_TAG = 123456789ab\n"
                        f"{recipe}\nall:\n\t@$(SONIC_SLAVE_BASE_BUILD)\n"
                    )
                    result = subprocess.run(
                        ["/usr/bin/make", "-s", "-f", str(makefile)],
                        cwd=root, capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(
                        result.returncode == 0, expected != "fail", result.stderr
                    )
                    if expected == "fail":
                        self.assertIn("Required slave base image", result.stdout)
                        self.assertNotIn("\nprepare", result.stdout)
                        self.assertNotIn("\nbuild", result.stdout)
                    elif expected == "build":
                        self.assertIn("\nprepare\nbuild\n", result.stdout)
                    else:
                        self.assertNotIn("\nbuild", result.stdout)
                        self.assertEqual("pull" in result.stdout, expected == "pull")


if __name__ == "__main__":
    unittest.main()
