import argparse
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile

import yaml


ROOT = Path(__file__).resolve().parents[2]
PIPELINE = yaml.safe_load(
    (ROOT / ".azure-pipelines/azure-pipelines-cache-equivalence.yml").read_text()
)
NORMAL_STAGES = PIPELINE["stages"][1][
    "${{ if and(eq(parameters.reuseBuildId, 0), eq(parameters.reuseABuildId, 0)) }}"
]
STEPS = yaml.safe_load(
    (ROOT / ".azure-pipelines/cache-equivalence-steps.yml").read_text()
)["steps"]
JOBS = yaml.safe_load(
    (ROOT / ".azure-pipelines/cache-equivalence-jobs.yml").read_text()
)["jobs"]
COMPARE = yaml.safe_load(
    (ROOT / ".azure-pipelines/cache-equivalence-compare-steps.yml").read_text()
)["steps"]
CHECKOUT = yaml.safe_load(
    (ROOT / ".azure-pipelines/cache-equivalence-checkout.yml").read_text()
)["steps"]
PLATFORM_SELECTION = yaml.safe_load(
    (ROOT / ".azure-pipelines/cache-equivalence-platform-selection.yml").read_text()
)["steps"]
SPEC = importlib.util.spec_from_file_location(
    "cache_equivalence_artifacts",
    ROOT / ".azure-pipelines/cache_equivalence_artifacts.py",
)
ARTIFACTS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ARTIFACTS)


def script_named(prefix, steps=STEPS):
    if prefix in ("Build A", "Build B", "Build C"):
        tree = prefix[-1]
        method = "rcache" if tree == "C" else "none"
        return f"export CACHE_METHOD={method}\n" + script_named("Build ${{").replace(
            "${{ parameters.tree }}", tree
        )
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
        matrix = next(
            block["vs"] for block in JOBS[0]["strategy"]["matrix"].values()
            if "vs" in block
        )
        self.env = dict(
            os.environ,
            PATH=f"{self.bin}:{os.environ['PATH']}",
            TRACE=str(self.root / "make.jsonl"),
            DOCKER_STATE=str(self.root / "docker.json"),
            CI_TOOLS=".azure-pipelines",
            EXPECTED_SOURCE="source",
            SLAVE_LOCK="",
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
if "init" in args:
    arch = next((arg.split("=", 1)[1] for arg in args
                 if arg.startswith("PLATFORM_ARCH=")), "amd64")
    slave = Path("sonic-slave-trixie")
    slave.mkdir(exist_ok=True)
    (slave / ("sources.list." + arch)).write_text("initialized mirror")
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
if "configure" in args:
    for distro in ("bookworm", "trixie"):
        slave = Path("sonic-slave-" + distro)
        (slave / "buildinfo/versions").mkdir(parents=True, exist_ok=True)
        (slave / "buildinfo/versions/versions-deb").write_text("package==1")
        (slave / "Dockerfile").write_text("FROM matching-base")
        (slave / "sources.list.amd64").write_text("pinned mirror")
if "showtag" in args:
    distro = next(arg.split("=")[1] for arg in args if arg.startswith("BLDENV="))
    print("sonic-slave-" + distro + ":123456789ab")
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
        self.install_command(
            "docker", """#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys
args = sys.argv[1:]
path = Path(os.environ["DOCKER_STATE"])
state = json.loads(path.read_text()) if path.exists() else {}
if args[0] == "pull":
    ref = args[1]
    changed = os.environ.get("MUTABLE_SLAVE_TAG") and "@" not in ref
    image_id = "sha256:" + ("c" if changed else "a") * 64
    if "@" in ref and os.environ.get("WRONG_PULLED_ID"):
        image_id = "sha256:" + "e" * 64
    repository = ref.split("@")[0] if "@" in ref else ref.rsplit(":", 1)[0]
    state[ref] = {
        "Id": image_id,
        "RepoDigests": [repository + "@sha256:" + ("d" if changed else "b") * 64],
    }
    state[image_id] = state[ref]
elif args[0] == "tag":
    state[args[2]] = state[args[1]]
elif args[:2] == ["image", "inspect"]:
    metadata = state[args[-1]]
    print(metadata["Id"] if "--format" in args else json.dumps([metadata]))
path.write_text(json.dumps(state))
""",
        )
        self.install_command("git", "#!/bin/bash\necho source\n")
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
        (self.root / ".azure-pipelines").mkdir()
        for name in ("artifacts", "slaves"):
            helper = Path(f".azure-pipelines/cache_equivalence_{name}.py")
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
            "$(Build.SourceVersion)": "source",
            "$(Pipeline.Workspace)": str(self.root),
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
            shutil.rmtree(self.root / "target")
        calls = [
            json.loads(line)
            for line in (self.root / "make.jsonl").read_text().splitlines()
        ]
        self.assertTrue(all(call["pull"] == "y" for call in calls))
        self.assertTrue(all(call["prebuilt"] == "y" for call in calls))
        self.assertEqual(sum(
            "cache-equivalence-collect" in call["args"] for call in calls
        ), 6)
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

    def test_native_arm_initialization_does_not_render_amd64_slave_inputs(self):
        for arch in ("armhf", "arm64"):
            with self.subTest(arch=arch):
                script = script_named("Prepare build").replace("$(arch)", arch)
                script = script.replace("$(buildPlatform)", "marvell-prestera")
                result = self.run_script(script)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                directory = self.root / "sonic-slave-trixie"
                self.assertEqual(
                    {path.name for path in directory.glob("sources.list.*")},
                    {"sources.list." + arch},
                )
                (directory / ("sources.list." + arch)).unlink()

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
            shutil.rmtree(self.root / "target")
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
        self.prepare()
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
        self.assertNotIn("task.setvariable", result.stdout)
        for step in COMPARE:
            if step.get("artifact", "").startswith(
                ("cache-equivalence-baseline-", "cache-equivalence-report-")
            ):
                self.assertIn("Ready']", step["condition"])
                self.assertNotEqual(step["condition"], "always()")

    def test_failed_comparison_report_is_still_publishable(self):
        report = self.staging / "report"
        report.mkdir()
        (report / "equivalence-report.json").write_text('{"status": "FAIL"}')
        result = self.run_script(script_named("Check report availability", COMPARE))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("variable=reportReady]true", result.stdout)
        self.assertNotIn("variable=baselineReady", result.stdout)

    def test_vs_exclusion_is_consistent_across_builds_and_comparison(self):
        for stage in NORMAL_STAGES:
            if stage["stage"] == "Audit":
                continue
            with self.subTest(stage=stage["stage"]):
                parameters = stage["jobs"][0]["parameters"]
                for name in ("vsOnly", "skipVs", "platformFilter"):
                    self.assertEqual(
                        parameters[name], "${{ parameters." + name + " }}",
                    )
                self.assertEqual(
                    parameters["sourceVersion"],
                    "${{ parameters.buildSourceVersion }}",
                )
                self.assertEqual(
                    parameters["reuseFreshA"], "${{ parameters.reuseFreshA }}",
                )

    def test_platform_filter_validates_targeted_recovery_and_default_matrix(self):
        comparison_only = PIPELINE["stages"][2][
            "${{ if ne(parameters.reuseABuildId, 0) }}"
        ][0]["jobs"][0]
        self.assertNotIn("condition", comparison_only)
        for steps in (NORMAL_STAGES[0]["jobs"][0]["steps"],
                      comparison_only["steps"]):
            selection = next(
                step for step in steps
                if step.get("template") == "cache-equivalence-platform-selection.yml"
            )
            for name in ("vsOnly", "skipVs", "platformFilter"):
                self.assertEqual(
                    selection["parameters"][name], "${{ parameters." + name + " }}",
                )
        script = script_named("Validate platform selection", PLATFORM_SELECTION)
        for requested, vs_only, skip_vs, succeeds in (
            ([], "false", "false", True),
            (["mellanox", "nvidia-bluefield"], "false", "true", True),
            (["misspelled-platform"], "false", "false", False),
            ({"mellanox": True}, "false", "false", False),
            (["mellanox"], "true", "false", False),
            (["vs"], "false", "true", False),
        ):
            with self.subTest(requested=requested, vs_only=vs_only, skip_vs=skip_vs):
                result = self.run_script(
                    script, PLATFORM_FILTER=json.dumps(requested),
                    VS_ONLY=vs_only, SKIP_VS=skip_vs,
                )
                self.assertEqual(result.returncode == 0, succeeds, result.stderr)

    def test_reused_fresh_a_drives_both_slave_lock_and_comparison_downloads(self):
        downloads = next(
            step["${{ if ne(parameters.tree, 'A') }}"] for step in STEPS
            if "${{ if ne(parameters.tree, 'A') }}" in step
        )
        self.assertIn("eq(variables['freshABuildId'], '0')", downloads[0]["condition"])
        self.assertIn("ne(variables['freshABuildId'], '0')", downloads[1]["condition"])
        lock = downloads[1]["inputs"]
        self.assertEqual(lock["pipelineId"], "$(freshABuildId)")
        self.assertEqual(lock["artifactName"], "cache-equivalence-slaves-$(cacheNs)")
        self.assertTrue(lock["allowFailedBuilds"])
        a = next(
            step["${{ if eq(parameters.reuseABuildId, 0) }}"] for step in COMPARE
            if "${{ if eq(parameters.reuseABuildId, 0) }}" in step
        )
        # A template parameter holding "$(freshABuildId)" is never expanded in
        # conditions, which selected the specific-build download with ID 0.
        self.assertIn("eq(variables['freshABuildId'], '0')", a[0]["condition"])
        self.assertIn("ne(variables['freshABuildId'], '0')", a[1]["condition"])
        self.assertEqual(a[1]["inputs"]["pipelineId"], "$(freshABuildId)")
        for job in JOBS:
            compare = next(
                step["${{ if eq(parameters.tree, 'compare') }}"][0]
                for step in job["steps"]
                if "${{ if eq(parameters.tree, 'compare') }}" in step
            )
            self.assertNotIn("freshABuildId", compare["parameters"])
        recovery = yaml.safe_load(
            (ROOT / ".azure-pipelines/cache-equivalence-recovery.yml").read_text()
        )
        stages = {stage["stage"]: stage for stage in recovery["stages"]}
        self.assertEqual(stages["Compare"]["variables"]["freshABuildId"], "0")
        self.assertEqual(
            a[1]["inputs"]["artifactName"], "cache-equivalence-treeA-$(cacheNs)",
        )
        verification = script_named("Verify transferred", COMPARE)
        self.assertIn("--source \"$EXPECTED_SOURCE\"", verification)
        self.assertIn("--platform \"$(buildPlatform)\" --arch \"$(arch)\"", verification)

    def test_a_only_producer_cannot_start_consumers_or_report_equivalence(self):
        parameters = {p["name"]: p for p in PIPELINE["parameters"]}
        self.assertFalse(parameters["freshAOnly"]["default"])
        normal = next(
            value for group in PIPELINE["stages"] for key, value in group.items()
            if "eq(parameters.reuseBuildId, 0)" in key
        )
        stages = {stage["stage"]: stage for stage in normal}
        self.assertNotIn("freshAOnly", stages["BuildA"].get("condition", ""))
        for name in ("BuildB", "BuildC", "Compare"):
            self.assertIn(
                "${{ not(parameters.freshAOnly) }}", stages[name]["condition"],
            )
        for job in JOBS:
            self.assertNotIn("variables['freshABuildId']", job["condition"])

    def test_build_stages_have_independent_budgets_and_sequential_pool_demand(self):
        stages = {stage["stage"]: stage for stage in NORMAL_STAGES}
        self.assertEqual(stages["BuildA"]["dependsOn"], [])
        self.assertEqual(stages["BuildB"]["dependsOn"], "BuildA")
        self.assertEqual(stages["BuildC"]["dependsOn"], "BuildB")
        self.assertEqual(
            stages["Compare"]["dependsOn"], ["BuildA", "BuildB", "BuildC"]
        )
        for tree in ("A", "B", "C"):
            template = stages[f"Build{tree}"]["jobs"][0]
            self.assertEqual(template["parameters"]["tree"], tree)
        for job in JOBS:
            self.assertGreaterEqual(job["timeoutInMinutes"], 1440)
            self.assertEqual(job["workspace"]["clean"], "all")
        downloads = next(
            step["${{ each tree in split('B,C', ',') }}"] for step in COMPARE
            if "${{ each tree in split('B,C', ',') }}" in step
        )
        self.assertEqual(
            downloads[0]["${{ if eq(parameters.reuseBuildId, 0) }}"][0]["download"],
            "current",
        )

    def test_split_builds_transfer_and_run_actual_comparator(self):
        self.prepare()
        (self.root / "scripts").symlink_to(ROOT / "scripts", target_is_directory=True)
        for tree in ("A", "B", "C"):
            result = self.run_script(script_named(f"Build {tree}"))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            wheel = self.staging / f"tree{tree}/target/python-wheels/fixture.whl"
            wheel.parent.mkdir(parents=True)
            with zipfile.ZipFile(wheel, "w") as archive:
                entry = zipfile.ZipInfo(
                    "fixture.py",
                    date_time=(2026, 1, ord(tree) - ord("A") + 1, 0, 0, 0),
                )
                archive.writestr(entry, "value = 1\n")
            manifest_path = self.staging / f"tree{tree}/manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["files"]["python-wheels/fixture.whl"] = ARTIFACTS.digest(wheel)
            manifest_path.write_text(json.dumps(manifest))
            shutil.rmtree(self.root / "target")
            (self.staging / f"tree{tree}").rename(
                self.root / f"cache-equivalence-tree{tree}-vs"
            )
        for prefix in ("Verify transferred", "Generate non-determinism", "Verify cache"):
            result = self.run_script(script_named(prefix, COMPARE))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for output in ("baseline", "report"):
            report = self.staging / output / "equivalence-report.json"
            self.assertTrue(report.stat().st_size)
            results = json.loads(report.read_text())["results"]
            self.assertTrue(any(
                result["artifact"] == "python-wheels/fixture.whl"
                and result["classification"] == "COSMETIC"
                for result in results
            ))

    def test_comparison_prerequisites_install_missing_tools_and_fail_closed(self):
        self.install_command("sudo", """#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys
with open(os.environ["TRACE"], "a") as trace:
    trace.write(json.dumps(sys.argv[1:]) + "\\n")
if "install" in sys.argv and not os.environ.get("BROKEN_INSTALL"):
    Path("tools-installed").touch()
""")
        probe = """
command() {
    if [[ "$1" == "-v" ]]; then
        case "$2" in
            unzip|unsquashfs|qemu-img|sfdisk|debugfs|fakeroot)
                [[ -f tools-installed ]]
                return
                ;;
            *) return 0 ;;
        esac
    fi
    builtin command "$@"
}
"""
        script = probe + script_named("Prepare and verify comparison", COMPARE)
        result = self.run_script(script, BROKEN_INSTALL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Required cache-equivalence tool unavailable: unzip", result.stderr)
        (self.root / "make.jsonl").unlink()
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [
            json.loads(line)
            for line in (self.root / "make.jsonl").read_text().splitlines()
        ]
        self.assertEqual(calls[0], ["-n", "apt-get", "update"])
        self.assertEqual(
            set(calls[1][7:]),
            {"unzip", "squashfs-tools", "qemu-utils", "fdisk", "e2fsprogs",
             "fakeroot"},
        )
        (self.root / "make.jsonl").unlink()
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.root / "make.jsonl").exists())

    def test_comparison_only_reuses_a_and_bc_without_any_build_stage(self):
        stages = PIPELINE["stages"][2]["${{ if ne(parameters.reuseABuildId, 0) }}"]
        self.assertEqual([stage["stage"] for stage in stages], ["Compare"])
        parameters = stages[0]["jobs"][1]["parameters"]
        self.assertEqual(parameters["tree"], "compare")
        for name in ("vsOnly", "skipVs", "platformFilter", "reuseBuildId",
                     "reuseABuildId"):
            self.assertEqual(parameters[name], "${{ parameters." + name + " }}")
        self.assertEqual(
            parameters["sourceVersion"], "${{ parameters.reuseSourceVersion }}",
        )
        for job in JOBS:
            with self.subTest(job=job["job"]):
                self.assertEqual(job["workspace"]["clean"], "all")
                compare = next(
                    step["${{ if eq(parameters.tree, 'compare') }}"][0]
                    for step in job["steps"]
                    if "${{ if eq(parameters.tree, 'compare') }}" in step
                )
                for name in ("reuseBuildId", "reuseABuildId"):
                    self.assertEqual(
                        compare["parameters"][name],
                        "${{ parameters." + name + " }}",
                    )
        validation = next(
            step["${{ if ne(parameters.reuseABuildId, 0) }}"] for step in COMPARE
            if "${{ if ne(parameters.reuseABuildId, 0) }}" in step
        )
        script = script_named("Validate comparison-only", validation)
        result = self.run_script(script, REUSED_BC_BUILD="0")
        self.assertNotEqual(result.returncode, 0)
        result = self.run_script(script, REUSED_BC_BUILD="1303408")
        self.assertEqual(result.returncode, 0, result.stderr)
        a = next(
            step["${{ else }}"][0]["inputs"] for step in COMPARE
            if "${{ else }}" in step
        )
        self.assertEqual(a["pipelineId"], "${{ parameters.reuseABuildId }}")
        self.assertTrue(a["allowFailedBuilds"])
        self.assertEqual(a["artifactName"], "cache-equivalence-treeA-$(cacheNs)")
        preflight = next(
            index for index, step in enumerate(COMPARE)
            if step.get("displayName") == "Prepare and verify comparison prerequisites"
        )
        download = next(
            index for index, step in enumerate(COMPARE)
            if "${{ if eq(parameters.reuseABuildId, 0) }}" in step
        )
        self.assertLess(preflight, download)

    def test_locked_b_ignores_republished_tags_and_rejects_wrong_pulled_content(self):
        self.prepare()
        result = self.run_script(script_named("Build A"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        shutil.rmtree(self.root / "target")
        lock = str(self.staging / "diagnostics/slave-images.json")
        result = self.run_script(
            script_named("Build B"), SLAVE_LOCK=lock, MUTABLE_SLAVE_TAG="1",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        a = json.loads((self.staging / "treeA/manifest.json").read_text())
        b = json.loads((self.staging / "treeB/manifest.json").read_text())
        self.assertEqual(a["provenance"], b["provenance"])
        shutil.rmtree(self.root / "target")
        result = self.run_script(
            script_named("Build C"), SLAVE_LOCK=lock, WRONG_PULLED_ID="1",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Pulled slave identity differs", result.stderr)
        self.assertFalse((self.root / "target").exists())

    def test_recovery_reuses_verified_pair_and_builds_only_matching_fresh_a(self):
        self.prepare()
        for tree in ("B", "C"):
            result = self.run_script(script_named(f"Build {tree}"))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            shutil.rmtree(self.root / "target")
        images = self.root / "images.json"
        images.write_text(json.dumps({
            distro: {
                "image": f"sonic-slave-{distro}:123456789ab",
                "reference": f"registry/sonic-slave-{distro}@sha256:" + "b" * 64,
            } for distro in ("bookworm", "trixie")
        }))
        lock = self.root / "reuse-lock.json"
        script = (
            "python3 .azure-pipelines/cache_equivalence_slaves.py reuse-lock "
            f"--tree-b {self.staging}/treeB --tree-c {self.staging}/treeC "
            f"--source source --platform vs --arch amd64 --images {images} "
            f"--output {lock}"
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.run_script(
            script_named("Build A"), SLAVE_LOCK=str(lock), MUTABLE_SLAVE_TAG="1",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        ARTIFACTS.verify(argparse.Namespace(
            trees=[self.staging / f"tree{tree}" for tree in ("A", "B", "C")],
            source="source", platform="vs", arch="amd64",
        ))
        manifest_path = self.staging / "treeC/manifest.json"
        original = json.loads(manifest_path.read_text())
        for field in ("source", "image_id", "inputs", "cache_hits"):
            changed = json.loads(json.dumps(original))
            if field == "source":
                changed["provenance"]["source"] = "other"
            elif field == "cache_hits":
                changed[field] = False
            else:
                changed["provenance"]["slaves"]["bookworm"][field] = "other"
            manifest_path.write_text(json.dumps(changed))
            with self.subTest(field=field):
                result = self.run_script(script)
                self.assertNotEqual(result.returncode, 0)
        manifest_path.write_text(json.dumps(original))
        (self.staging / "treeB/target/sonic-vs.img.gz").write_text("corrupt")
        result = self.run_script(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("incomplete or corrupt", result.stderr)

    def test_audit_runs_once_and_preserves_partial_failure_evidence(self):
        jobs = NORMAL_STAGES[0]["jobs"]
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


class PinnedCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.env = dict(
            os.environ,
            GIT_AUTHOR_NAME="Fixture",
            GIT_AUTHOR_EMAIL="fixture@example.invalid",
            GIT_COMMITTER_NAME="Fixture",
            GIT_COMMITTER_EMAIL="fixture@example.invalid",
            GIT_ALLOW_PROTOCOL="file",
        )
        self.child = self.root / "child"
        self.repo = self.root / "repo"
        for repo in (self.child, self.repo):
            repo.mkdir()
            self.git(repo, "init")
        (self.child / "content").write_text("authorized")
        self.git(self.child, "add", ".")
        self.git(self.child, "commit", "-m", "authorized")
        self.child_sha = self.git(self.child, "rev-parse", "HEAD")
        self.git(self.repo, "submodule", "add", str(self.child), "dependency")
        self.git(self.repo, "commit", "-m", "authorized parent")
        self.source = self.git(self.repo, "rev-parse", "HEAD")
        (self.child / "content").write_text("moving merge")
        self.git(self.child, "commit", "-am", "new child")
        self.git(self.repo / "dependency", "fetch")
        self.git(
            self.repo / "dependency", "checkout",
            self.git(self.child, "rev-parse", "HEAD"),
        )
        self.git(self.repo, "commit", "-am", "moving merge")
        self.moving = self.git(self.repo, "rev-parse", "HEAD")

    def git(self, repo, *args):
        return subprocess.run(
            ["git", *args], cwd=repo, env=self.env, check=True,
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()

    def pin(self, source):
        script = script_named("Pin checkout", CHECKOUT).replace(
            "$(Build.ArtifactStagingDirectory)", str(self.root / "artifacts")
        )
        return subprocess.run(
            ["bash", "-e", "-s"], input=script, cwd=self.repo,
            env=dict(self.env, EXPECTED_SOURCE=source),
            capture_output=True, text=True, timeout=30,
        )

    def test_moving_merge_is_pinned_before_submodule_initialization(self):
        for steps in (STEPS, COMPARE, NORMAL_STAGES[0]["jobs"][0]["steps"]):
            self.assertEqual(
                steps[0]["template"], "cache-equivalence-checkout.yml"
            )
        self.assertFalse(
            CHECKOUT[0]["${{ if eq(parameters.checkoutRepository, true) }}"][0][
                "submodules"
            ]
        )
        self.assertFalse(COMPARE[0]["parameters"]["submodules"])
        result = self.pin(self.source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        submodule_steps = CHECKOUT[2]["${{ if eq(parameters.submodules, true) }}"]
        subprocess.run(
            ["bash", "-e", "-c", submodule_steps[0]["script"]],
            cwd=self.repo, env=self.env, check=True,
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), self.source)
        self.assertEqual(
            self.git(self.repo / "dependency", "rev-parse", "HEAD"), self.child_sha
        )
        diagnostics = (self.root / "artifacts/diagnostics/checkout.txt").read_text()
        self.assertIn(f"Agent checkout: {self.moving}", diagnostics)
        self.assertIn(f"Pinned checkout: {self.source}", diagnostics)

    def test_unavailable_or_nonimmutable_source_fails_without_using_moving_head(self):
        for source in ("0" * 40, "refs/pull/31199/merge", ""):
            with self.subTest(source=source):
                result = self.pin(source)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(
                    self.git(self.repo, "rev-parse", "HEAD"), self.moving
                )
                self.assertNotIn("Pinned checkout:", result.stdout)

    def test_recovery_fetches_exact_original_source_not_the_moving_ref(self):
        clone = self.root / "shallow"
        subprocess.run(
            ["git", "clone", "--depth=1", self.repo.as_uri(), str(clone)],
            env=self.env, check=True, capture_output=True, timeout=30,
        )
        script = script_named("Pin checkout", CHECKOUT).replace(
            "$(Build.ArtifactStagingDirectory)", str(self.root / "artifacts")
        )
        result = subprocess.run(
            ["bash", "-e", "-s"], input=script, cwd=clone,
            env=dict(self.env, EXPECTED_SOURCE=self.source, FETCH_SOURCE="True"),
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.git(clone, "rev-parse", "HEAD"), self.source)

    def test_recovery_checks_out_once_before_selecting_original_source(self):
        recovery = yaml.safe_load(
            (ROOT / ".azure-pipelines/cache-equivalence-recovery.yml").read_text()
        )["stages"][0]["jobs"][0]["steps"]
        build = next(
            step for step in recovery
            if step.get("template") == "cache-equivalence-steps.yml"
        )
        self.assertEqual(
            recovery[0]["template"], "cache-equivalence-checkout.yml"
        )
        self.assertFalse(build["parameters"]["checkoutRepository"])
        self.assertTrue(build["parameters"]["fetchSource"])
        self.assertEqual(
            STEPS[0]["parameters"]["checkoutRepository"],
            "${{ parameters.checkoutRepository }}",
        )


class ArtifactTransferTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.target = self.root / "target"
        self.target.mkdir()
        self.installer = self.target / "sonic-vs.img.gz"
        self.installer.write_bytes(b"installer")
        for relative in (
            "debs/bookworm/package.deb", "debs/trixie/package.udeb",
            "python-wheels/bookworm/package.whl", "docker-router.gz",
            "trixie/docker-router.gz", "docker/subdir/image.gz",
            "debs/work/intermediate.o", "fsroot/bin/work", "build.log",
        ):
            path = self.target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"artifact")
        self.diagnostics = self.root / "diagnostics"
        for distro in ("bookworm", "trixie"):
            directory = self.diagnostics / f"sonic-slave-{distro}"
            directory.mkdir(parents=True)
            (directory / "image-id.txt").write_text("sha256:identity")
            (directory / "Dockerfile").write_text("FROM matching-base")
        (self.diagnostics / "cache-hits.txt").write_text("[ CACHE::LOADED ] package")
        self.trees = [self.root / tree for tree in ("A", "B", "C")]
        self.args = argparse.Namespace(
            target=self.target, installer=self.installer, diagnostics=self.diagnostics,
            source="source", platform="vs", arch="amd64", trees=self.trees,
        )
        for tree in self.trees:
            self.args.output = tree
            ARTIFACTS.pack(self.args)

    def test_only_comparator_inputs_are_transferred_with_relative_paths(self):
        files = {
            str(path.relative_to(self.trees[0] / "target"))
            for path in (self.trees[0] / "target").rglob("*") if path.is_file()
        }
        self.assertEqual(files, {
            "sonic-vs.img.gz", "debs/bookworm/package.deb",
            "debs/trixie/package.udeb", "python-wheels/bookworm/package.whl",
            "docker-router.gz", "trixie/docker-router.gz", "docker/subdir/image.gz",
        })
        ARTIFACTS.verify(self.args)

    def test_missing_or_corrupt_transferred_output_is_rejected(self):
        (self.trees[1] / "target/sonic-vs.img.gz").unlink()
        with self.assertRaisesRegex(ValueError, "incomplete or corrupt"):
            ARTIFACTS.verify(self.args)

    def test_different_source_or_slave_inputs_are_rejected(self):
        manifest_path = self.trees[1] / "manifest.json"
        original = json.loads(manifest_path.read_text())
        for field in ("source", "image_id", "inputs"):
            manifest = json.loads(json.dumps(original))
            if field == "source":
                manifest["provenance"]["source"] = "different-source"
            else:
                manifest["provenance"]["slaves"]["bookworm"][field] = "different"
            manifest_path.write_text(json.dumps(manifest))
            with self.subTest(field=field), self.assertRaises(ValueError):
                ARTIFACTS.verify(self.args)

    def test_cached_tree_without_hit_evidence_is_rejected(self):
        path = self.trees[2] / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["cache_hits"] = False
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "no cache-hit"):
            ARTIFACTS.verify(self.args)


class VersionCacheCollectorTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        utils = self.root / "src/sonic-build-hooks/scripts/utils.sh"
        utils.parent.mkdir(parents=True)
        utils.touch()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        docker = self.bin / "docker"
        docker.write_text("""#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys
args = sys.argv[1:]
with open("docker.jsonl", "a") as stream:
    stream.write(json.dumps(args) + "\\n")
if args[:2] == ["container", "inspect"]:
    sys.exit(1)
if args[0] == "run":
    sys.exit(int(os.environ.get("CACHE_STATUS", "1")))
if args[0] == "build":
    sys.exit(int(os.environ.get("BUILD_STATUS", "0")))
if args[0] == "cp" and args[2].endswith(":/cache.tgz"):
    sys.exit(int(os.environ.get("COPY_STATUS", "0")))
""")
        docker.chmod(0o700)
        j2 = self.bin / "j2"
        j2.write_text("#!/bin/bash\necho 'FROM image AS final'\n")
        j2.chmod(0o700)

    def collect(self, **env):
        return subprocess.run(
            ["bash", str(ROOT / "scripts/collect_docker_version_files.sh"),
             "sonic-slave-bookworm", "target", "sonic-slave-bookworm:123",
             ".", "Dockerfile"],
            cwd=self.root, env=dict(
                os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", **env
            ),
            capture_output=True, text=True, timeout=10,
        )

    def calls(self):
        return [
            json.loads(line)
            for line in (self.root / "docker.jsonl").read_text().splitlines()
        ]

    def test_published_slave_without_cache_still_collects_versions_and_logs(self):
        result = self.collect(CACHE_STATUS="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertFalse(any(call[0] == "build" for call in calls))
        copied = [call[2] for call in calls if call[0] == "cp"]
        for path in ("os-release", "pre-versions", "post-versions", "log"):
            self.assertTrue(any(source.endswith("/" + path) for source in copied))
        self.assertNotIn("cache.base64", result.stderr)
        self.assertEqual(calls[-1][:2], ["container", "rm"])

    def test_image_cache_is_exported_before_cleanup(self):
        result = self.collect(CACHE_STATUS="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        export = next(i for i, call in enumerate(calls)
                      if call[0] == "cp" and call[2].endswith(":/cache.tgz"))
        cleanup = next(i for i, call in enumerate(calls) if call[0] == "build")
        self.assertLess(export, cleanup)
        self.assertIn("final", calls[cleanup])

    def test_unexpected_probe_copy_or_cleanup_failure_is_not_ignored(self):
        for env in (
            {"CACHE_STATUS": "125"},
            {"CACHE_STATUS": "0", "COPY_STATUS": "1"},
            {"CACHE_STATUS": "0", "BUILD_STATUS": "1"},
        ):
            with self.subTest(env=env):
                result = self.collect(**env)
                self.assertNotEqual(result.returncode, 0)


class SedutilPackagingTests(unittest.TestCase):
    def test_sedutil_rules_preserve_the_default_make_goal(self):
        for prefix in ("", "existing:\n\t@printf 'original default goal\\n'\n"):
            with self.subTest(prefix=prefix):
                with tempfile.TemporaryDirectory() as directory:
                    makefile = Path(directory) / "Makefile"
                    makefile.write_text(
                        prefix
                        + "CONFIGURED_ARCH := amd64\nDEBS_PATH := target/debs\n"
                        "include rules/sedutil.mk\n"
                        "all:\n\t@printf 'original default goal\\n'\n"
                    )
                    result = subprocess.run(
                        ["/usr/bin/make", "-s", "-f", str(makefile)],
                        cwd=ROOT, capture_output=True, text=True, check=True,
                    )
                    self.assertEqual(result.stdout, "original default goal\n")

    def test_sedutil_package_modes_do_not_depend_on_caller_umask(self):
        marker = "$(addprefix $(DEBS_PATH)/, $(SONIC_MAKE_DEBS)) :"
        source = (ROOT / "slave.mk").read_text().split(marker, 1)[1]
        recipe = marker + source.split(
            "# Build project with dpkg-buildpackage", 1
        )[0]
        for caller, configured, expected in (
            (0o002, None, 0o755), (0o022, None, 0o755), (0o002, "", 0o775),
            (0o022, "0002", 0o775), (0o002, "invalid", None),
        ):
            with self.subTest(caller=caller, configured=configured):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    project = root / "source"
                    project.mkdir()
                    packaging = (ROOT / "src/sedutil/Makefile").read_text()
                    # Exercise the unchanged packaging recipe, without its cleanup.
                    (project / "Makefile").write_text(
                        packaging.split("\n\t# Cleanup", 1)[0]
                    )
                    archive = root / "sedutil-cli-1.15-5ad84d8.zip"
                    with zipfile.ZipFile(archive, "w") as bundle:
                        bundle.writestr("sedutil-cli", b"fixed executable bytes")
                    commands = root / "bin"
                    commands.mkdir()
                    wget = commands / "wget"
                    wget.write_text(
                        "#!/usr/bin/python3\n"
                        "import os,shutil,sys\n"
                        "from pathlib import Path\n"
                        "shutil.copyfile(os.environ['OFFLINE_ARCHIVE'], "
                        "Path(sys.argv[-1]).name)\n"
                    )
                    wget.chmod(0o755)
                    (root / "target/debs/trixie").mkdir(parents=True)
                    (root / ".platform").touch()
                    (root / "scripts/package_build_shell").mkdir(parents=True)
                    shutil.copy2(ROOT / "scripts/package_build_shell/bash",
                                 root / "scripts/package_build_shell/bash")
                    makefile = root / "Makefile"
                    makefile.write_text(
                        ".ONESHELL:\n.SECONDEXPANSION:\n"
                        "SHELL := /bin/bash\n.SHELLFLAGS := -ec\n"
                        "export CONFIGURED_ARCH := amd64\n"
                        "DEBS_PATH := target/debs/trixie\n"
                        f"include {ROOT / 'rules/sedutil.mk'}\n"
                        "$(SEDUTIL)_SRC_PATH := source\n"
                        "SONIC_CONFIG_MAKE_JOBS := 1\n"
                        + recipe
                    )
                    name = "sedutil_1.15-5ad84d8_amd64.deb"
                    arguments = ["/usr/bin/make", "-s", "target/debs/trixie/" + name]
                    if configured is not None:
                        arguments.append(name + "_BUILD_UMASK=" + configured)
                    result = subprocess.run(
                        arguments, cwd=root, capture_output=True, text=True,
                        umask=caller, env=dict(
                            os.environ, PATH=f"{commands}:{os.environ['PATH']}",
                            OFFLINE_ARCHIVE=str(archive),
                        ),
                    )
                    if expected is None:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertFalse((root / "target/debs/trixie" / name).exists())
                        continue
                    self.assertEqual(result.returncode, 0,
                                     result.stdout + result.stderr)
                    payload = subprocess.run(
                        ["dpkg-deb", "--fsys-tarfile",
                         str(root / "target/debs/trixie" / name)],
                        check=True, capture_output=True,
                    ).stdout
                    with tarfile.open(fileobj=io.BytesIO(payload)) as package:
                        for item in package:
                            if item.isdir():
                                self.assertEqual(item.mode, expected, item.name)
                        self.assertEqual(
                            package.getmember("./usr/local/bin/sedutil-cli").mode,
                            0o755,
                        )

    def test_sedutil_umask_changes_the_cache_key_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            makefile = Path(directory) / "Makefile"
            makefile.write_text(
                "CONFIGURED_ARCH := amd64\nSRC_PATH := src\n"
                "SONIC_COMMON_FLAGS_LIST := common\n"
                "include rules/sedutil.mk rules/sedutil.dep\n"
                "all:\n\t@printf '%s\\n' '$($(SEDUTIL)_DEP_FLAGS)'\n"
            )
            flags = []
            for mask in ("0022", "0027"):
                result = subprocess.run(
                    ["/usr/bin/make", "-s", "-f", str(makefile),
                     "sedutil_1.15-5ad84d8_amd64.deb_BUILD_UMASK=" + mask],
                    cwd=ROOT, capture_output=True, text=True, check=True,
                )
                flags.append(result.stdout)
                self.assertIn(mask, result.stdout)
            self.assertNotEqual(*flags)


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
