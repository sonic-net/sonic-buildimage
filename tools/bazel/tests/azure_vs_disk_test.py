"""Check which configured Bazel disks Azure publishes under each public filename."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[3]


class AzureVsDiskTest(unittest.TestCase):
    def test_draft_pilot_waits_off_agent_for_its_published_merge_commit(self):
        """An old or unset publication cannot start the importer; a matching revision opens only the T0 path."""
        pipeline = yaml.safe_load((ROOT / "azure-pipelines.yml").read_text())
        resource = next(r for r in pipeline["resources"]["repositories"] if r["repository"] == "publishedT0Disk")
        self.assertEqual((resource["endpoint"], resource["name"], resource["ref"]),
                         ("sonic-net", "securely1g/sonic-buildimage", "refs/heads/bazel-t0-31303-published"))
        variables = {v["name"]: v for v in pipeline["variables"] if "name" in v}
        pilot = "securely1g/sonic-buildimage"
        source = "${{ if and(eq(variables['Build.Reason'], 'PullRequest'), " \
                 "eq(variables['Build.SourceBranch'], 'refs/pull/31303/merge')) }}"
        self.assertEqual(variables["bazelVsT0Repository"][source]["value"], pilot)
        gate = variables["bazelVsT0DiskReady"]
        fork = "${{ if eq(variables.bazelVsT0Repository, 'securely1g/sonic-buildimage') }}"
        published = "resources.repositories.publishedT0Disk.version"
        # The explicit nonempty check fails closed even if both revisions are absent.
        self.assertEqual(gate[fork]["value"],
                         f"$[ and(ne({published}, ''), eq({published}, variables['Build.SourceVersion'])) ]")
        self.assertEqual(gate["${{ else }}"]["value"], "true")
        stages = {stage["stage"]: stage for stage in pipeline["stages"] if "stage" in stage}
        self.assertEqual(stages["CacheKeyLint"]["condition"],
                         f"and(eq(variables['Build.Reason'], 'PullRequest'), ne(variables['bazelVsT0Repository'], '{pilot}'))")
        self.assertIs(stages["VulnScan"]["condition"], False)

    def test_pilot_imports_one_disk_and_tests_it_in_the_same_azure_build(self):
        """The pilot's T0 test must consume the verified disk without scheduling an Azure image build."""
        pipeline = yaml.safe_load((ROOT / "azure-pipelines.yml").read_text())
        parameters = {p["name"]: p for p in pipeline["parameters"]}
        self.assertIs(parameters["BAZEL_VS_T0"]["default"], False)
        stages = {s["stage"]: s for s in pipeline["stages"] if "stage" in s}
        for name in ("BuildVS", "Build"):
            self.assertIn("eq(variables['bazelVsT0Repository'], 'none')", stages[name]["condition"])
        self.assertIn("in(dependencies.BuildVS.result, 'Succeeded', 'SucceededWithIssues')",
                      stages["Test"]["condition"])

        entry = next(s for s in pipeline["stages"] if s.get("template") == ".azure-pipelines/bazel-vs-t0.yml")
        pilot = yaml.safe_load((ROOT / entry["template"]).read_text())
        import_stage, t0 = pilot["stages"]
        self.assertEqual(import_stage["condition"], "and(succeeded(), ne(variables['bazelVsT0Repository'], 'none'), "
                         "eq(variables['bazelVsT0DiskReady'], 'true'))")
        checkout, download, publish = import_stage["jobs"][0]["steps"]
        self.assertEqual(checkout["checkout"], "self")
        self.assertIn("import_vs_disk.py", download["bash"])
        self.assertNotRegex(download["bash"], r"\b(?:make|bazel(?:isk)?\s+build)\b")
        self.assertIn('--revision "$BUILD_SOURCEVERSION"', download["bash"])
        self.assertIn('"$BUILD_ARTIFACTSTAGINGDIRECTORY/target"', download["bash"])
        self.assertEqual((publish["publish"], publish["artifact"]),
                         ("$(Build.ArtifactStagingDirectory)", "sonic-buildimage.vs"))

        self.assertEqual(t0["dependsOn"], import_stage["stage"])
        self.assertIn("eq(dependencies.ImportBazelVS.result, 'Succeeded')", t0["condition"])
        test_revision = next(v for v in t0["variables"] if v.get("name") == "sonicMgmtCommit")
        self.assertEqual(test_revision["value"], "$[ resources.repositories['sonic-mgmt'].version ]")
        job, = t0["jobs"]
        checkout, lifecycle = job["steps"]
        self.assertEqual(checkout["checkout"], "sonic-mgmt")
        self.assertEqual(lifecycle["template"], ".azure-pipelines/run-test-elastictest-template.yml@sonic-mgmt")
        args = lifecycle["parameters"]
        self.assertEqual((args["TOPOLOGY"], args["NUM_ASIC"], args["TEST_PLAN_NUM"]), ("t0", 1, "1"))
        self.assertEqual((args["KVM_BUILD_ID"], args["KVM_IMAGE_BUILD_PIPELINE_ID"]),
                         ("$(Build.BuildId)", "$(System.DefinitionId)"))
        self.assertEqual(args["MGMT_COMMIT_HASH"], "$(sonicMgmtCommit)")
        self.assertEqual(set(args["SCRIPTS"].split(",")),
                         {"bgp/test_bgp_fact.py", "route/test_static_route.py::test_static_route"})
        self.assertEqual((args["STOP_ON_FAILURE"], args["EXPECTED_RESULT"]), ("True", "SUCCESS"))

    def init_repository(self, work):
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Test", "-c",
                                            "user.email=test@example.org", *args], cwd=work, text=True)
        git("init", "--quiet")
        (work / "MODULE.bazel").write_text("original\n")
        git("add", ".")
        git("commit", "--quiet", "-m", "fixture")
        return git

    def test_version_on_clean_and_dirty_tagged_checkouts(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            git = self.init_repository(work)
            git("tag", "fixture")
            command = ["bash", "-eu", "-c", 'source "$1"; sonic_get_version', "bash", ROOT / "functions.sh"]
            env = os.environ.copy()
            env.pop("BUILD_TIMESTAMP", None)
            self.assertEqual(subprocess.check_output(command, cwd=work, env=env, text=True).strip(), "fixture")
            (work / "MODULE.bazel").write_text("modified\n")
            self.assertRegex(subprocess.check_output(command, cwd=work, env=env, text=True).strip(),
                             r"^fixture-dirty-\d{8}\.\d{6}$")
            env["BUILD_TIMESTAMP"] = "custom"
            self.assertEqual(subprocess.check_output(command, cwd=work, env=env, text=True).strip(),
                             "fixture-dirty-custom")

    def test_namespace_maps_azure_worker_and_cache_to_host_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            tools = work / "tools/bazel/ci"
            tools.mkdir(parents=True)
            for name in ("build_vs_disk.sh", "azure-vs.Dockerfile"):
                shutil.copyfile(ROOT / "tools/bazel/ci" / name, tools / name)
            (tools / "vs_build_identity.py").touch()
            shutil.copyfile(ROOT / "functions.sh", work / "functions.sh")
            docker = work / "docker"
            docker.write_text('''#!/bin/sh
if [ "$1" = build ]; then
    echo worker
else
    printf '%s\n' "$@" > run-args
fi
''')
            docker.chmod(0o755)
            env = dict(os.environ, PATH=f"{work}:{os.environ['PATH']}", XDG_CACHE_HOME=str(work / "cache"),
                       SONIC_IMAGE_VERSION="test")
            env.pop("USER", None)
            subprocess.run(["bash", tools / "build_vs_disk.sh"], cwd=work, env=env, check=True)
            args = (work / "run-args").read_text().splitlines()
            self.assertIn("HOME=/root", args)
            self.assertIn(f"{work / 'cache' / 'sonic-azure-vs'}:/root", args)
            self.assertIn(f"USER={os.getuid()}", args)
            self.assertIn(f"--map-users=0:{os.getuid()}:1", args)
            self.assertIn(f"--map-groups=0:{os.getgid()}:1", args)
            self.assertEqual(args[args.index("--entrypoint") + 1], "/usr/bin/unshare")
            self.assertEqual(set(arg for arg in args if arg.startswith("--cap-add=")),
                             {"--cap-add=SETUID", "--cap-add=SETGID", "--cap-add=SETFCAP",
                              "--cap-add=SYS_ADMIN"})
            for flag in ("--cap-drop=ALL", "--security-opt=no-new-privileges", "seccomp=unconfined",
                         "apparmor=unconfined", "systempaths=unconfined"):
                self.assertIn(flag, args)
            self.assertLess(args.index("--setuid=0"), args.index("--worker"))

    def test_kubernetes_pin_changes_trigger_pr_disk(self):
        template = (ROOT / ".azure-pipelines/template-skipvstest.yml").read_text()
        script = textwrap.dedent(template.split("- script: |\n", 1)[1].split("    displayName:", 1)[0])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            git = self.init_repository(work)
            git("update-ref", "refs/remotes/origin/target", "HEAD")
            command = ["bash", "-c", script.replace("$(System.PullRequest.TargetBranchName)", "target")]
            for name, changed in (("other", "NO"), ("MODULE.bazel", "YES")):
                (work / name).write_text("modified\n")
                git("add", name)
                git("commit", "--quiet", "-m", name)
                result = subprocess.run(command, cwd=work, text=True, capture_output=True, check=True)
                self.assertIn(f"K8S_MASTER_CHANGED;]{changed}", result.stdout)

    def test_installer_and_disk_share_a_scan_and_attest_their_own_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            scripts = work / "scripts"
            scripts.mkdir()
            shutil.copyfile(ROOT / "scripts/sbom_emit_provenance.py", scripts / "sbom_emit_provenance.py")
            scan = scripts / "build_sbom.sh"
            scan.write_text('''#!/bin/sh
set -eu
echo scan >> calls
printf '{"metadata": {"component": {"name": "sonic-vs"}}}' > "$TARGET_PATH/$SBOM_TARGET_ARTIFACT.cdx.json"
echo spdx > "$TARGET_PATH/$SBOM_TARGET_ARTIFACT.spdx.json"
''')
            scan.chmod(0o755)
            (work / "store").write_text('{"images": []}')
            (work / "catalog").write_text('{"containers": {}}')
            products = ("sonic-vs.img.gz", "sonic-vs.bin")
            target = work / "target"
            target.mkdir()
            for name in products:
                (target / name).write_bytes(name.encode())
                (target / (name + ".intoto.json")).write_text("stale")
            vs = "//tools/bazel/image/vs:"
            command = ["python3", ROOT / "tools/bazel/ci/vs_disk_metadata.py",
                       "--disk", "target/" + products[0], "--bazel-target", vs + products[0],
                       "--companion", "target/" + products[1], vs + products[1],
                       "--store", "store", "--execroot", ".", "--catalog", "catalog",
                       "--squashfs", "fixture", "--unsquashfs", "/bin/true"]
            env = dict(os.environ, ENABLE_SBOM="y", SBOM_FORMAT="both")
            subprocess.run(command, cwd=work, env=env, check=True)
            self.assertEqual((work / "calls").read_text().splitlines(), ["scan"])
            for suffix in (".cdx.json", ".spdx.json"):
                self.assertEqual((target / (products[0] + suffix)).read_bytes(),
                                 (target / (products[1] + suffix)).read_bytes())
            for name in products:
                evidence = json.loads((target / (name + ".intoto.json")).read_text())
                self.assertEqual(evidence["subject"],
                                 [{"name": name, "digest": {"sha256": hashlib.sha256(name.encode()).hexdigest()}}])
                definition = evidence["predicate"]["buildDefinition"]
                self.assertEqual(definition["externalParameters"]["bazelTarget"], vs + name)
                self.assertIn("file://target/" + name + ".cdx.json",
                              [dep["uri"] for dep in definition["resolvedDependencies"]])
            subprocess.run(command, cwd=work, env=dict(env, ENABLE_SBOM="n"), check=True)
            for name in products:
                for suffix in (".cdx.json", ".spdx.json", ".intoto.json"):
                    self.assertFalse((target / (name + suffix)).exists())

    def test_each_public_disk_comes_from_its_requested_configuration(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            tools = work / "tools/bazel/ci"
            tools.mkdir(parents=True)
            for name in ("build_vs_disk.sh", "vs_disk_metadata.py"):
                shutil.copyfile(ROOT / "tools/bazel/ci" / name, tools / name)
            (tools / "source_mirrors.py").write_text("")
            catalog = work / "tools/bazel/image/vs/metadata/containers.json"
            catalog.parent.mkdir(parents=True)
            catalog.write_text(json.dumps({"containers": {"docker-hft": {"local_package": False}}}))
            (work / "target").mkdir()
            (work / "layout").mkdir()
            stub = work / "bazel"
            stub.write_text("""#!/usr/bin/env python3
from pathlib import Path
import sys
if sys.argv[1] == 'info':
    print(Path.cwd())
    sys.exit(0)
assert sys.argv[1] == 'build', sys.argv
output = Path('bazel-bin/tools/bazel/image/vs')
output.mkdir(parents=True, exist_ok=True)
profile = next((arg for arg in sys.argv if arg.endswith(('variant=debug', 'master=true'))), 'runtime')
for label in sys.argv[2:]:
    if label.startswith('//'):
        name = label.split(':')[-1]
        if name == 'uefi_vars':
            name = 'sonic-vs.img-uefi_vars.fd'
        (output / name).write_text(profile)
(output / 'docker_store.inputs.json').write_text('{"images":[["layout","docker-hft:{version}"]]}')
""")
            stub.chmod(0o755)
            env = dict(os.environ, PATH=f"{work}:{os.environ['PATH']}", SONIC_IMAGE_VERSION="test",
                       ENABLE_SBOM="n", ENABLE_SOURCE_ARCHIVE="n", BUILD_MULTIASIC_KVM="y")
            subprocess.run(["bash", tools / "build_vs_disk.sh", "--worker", "--debug", "--kubernetes", "--vhdx"],
                           cwd=work, env=env, check=True)
            target = work / "target"
            expected = {
                "sonic-vs-dbg.img.gz": "--//tools/bazel/image/vs:variant=debug",
                "sonic-vs-k8s.vhdx.gz": "--//tools/bazel/image/vs:include_kubernetes_master=true",
                **dict.fromkeys(("sonic-vs.img.gz", "sonic-vs.img-uefi.img.gz", "sonic-vs.img-uefi_vars.fd",
                                 "sonic-4asic-vs.img.gz", "sonic-6asic-vs.img.gz", "sonic-vs.bin", "sonic-vs.vhdx"),
                                "runtime"),
            }
            for name, profile in expected.items():
                self.assertEqual((target / name).read_text(), profile, name)
            for name in ("sonic-vs.img.gz", "sonic-vs-dbg.img.gz", "sonic-vs-k8s.vhdx.gz"):
                self.assertEqual((target / (name + ".dockers")).read_text(), "target/docker-hft.gz\n")


if __name__ == "__main__":
    unittest.main()
