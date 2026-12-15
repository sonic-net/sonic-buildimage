"""Check routing, image publication, and test inputs for the Azure VS pipeline."""

import ast
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[3]


def condition_value(expression, context):
    """Exercise the Azure conditions against PR metadata and stage outcomes."""
    expression = expression.strip().removeprefix("$[").removesuffix("]").strip()
    # Azure function calls such as and(...) use Python keywords. Parse the
    # expression as data and evaluate only the functions used by this pipeline.
    expression = re.sub(r"\b(and|or|in|not)\(", r"\1_(", expression)
    functions = {
        "and": lambda *values: all(values), "or": lambda *values: any(values),
        "not": lambda value: not value, "canceled": lambda: context.get("canceled", False),
        "succeeded": lambda: True, "coalesce": lambda *values: next((v for v in values if v), ""),
        "eq": lambda left, right: left == right, "ne": lambda left, right: left != right,
        "in": lambda value, *choices: value in choices, "format": str.format,
        "iif": lambda condition, yes, no: yes if condition else no,
    }

    def resolve(node):
        if isinstance(node, ast.Call):
            return functions[node.func.id.rstrip("_")](*(resolve(arg) for arg in node.args))
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.Name, ast.Attribute, ast.Subscript)):
            return context.get(ast.unparse(node), "")
        raise ValueError(f"Unexpected Azure expression: {ast.dump(node)}")

    return resolve(ast.parse(" ".join(expression.split()), mode="eval").body)


class AzureVsDiskTest(unittest.TestCase):
    def test_only_upstream_fork_prs_probe_the_tag_and_manual_opt_in_stays_scoped(self):
        """Azure may report the upstream URL for a fork PR; GitHub supplies the authoritative identity."""
        pipeline = yaml.safe_load((ROOT / "azure-pipelines.yml").read_text())
        variables = {v["name"]: v for v in pipeline["variables"] if "name" in v}
        producer = variables["explicitVsProducer"]
        template = yaml.safe_load((ROOT / ".azure-pipelines/bazel-vs-t0.yml").read_text())
        select, _ = template["stages"]
        fork = "securely1g/sonic-buildimage"
        upstream = "sonic-net/sonic-buildimage"
        configured = {
            "Build.Reason": "PullRequest", "Build.Repository.Name": upstream,
            "System.PullRequest.SourceRepositoryUri": "https://github.com/" + upstream,
            "System.PullRequest.IsFork": "True", "System.PullRequest.TargetBranch": "master",
        }
        for changes, expected in (
            ({}, True), ({"System.PullRequest.TargetBranch": "refs/heads/master"}, True),
            ({"System.PullRequest.IsFork": "False"}, False), ({"System.PullRequest.IsFork": ""}, False),
            ({"System.PullRequest.TargetBranch": "202605"}, False),
            ({"Build.Repository.Name": fork}, False), ({"Build.Reason": "Manual"}, False),
        ):
            with self.subTest(changes=changes):
                context = {f"variables['{key}']": value for key, value in (configured | changes).items()}
                self.assertEqual(condition_value(select["condition"], context), expected)
        self.assertEqual(producer["${{ else }}"]["value"], "none")
        opt_in = next(key for key in producer if "parameters.BAZEL_VS_T0" in key)
        self.assertEqual(producer[opt_in]["value"], "${{ variables['Build.Repository.Name'] }}")
        for reason, repo, enabled, is_fork, expected in (
            ("Manual", fork, True, "", False), ("Manual", upstream, True, "", True),
            ("Manual", fork, False, "", False), ("IndividualCI", fork, True, "", False),
            ("PullRequest", upstream, True, "True", False), ("PullRequest", upstream, True, "", False),
            ("PullRequest", fork, True, "False", False), ("PullRequest", upstream, True, "False", True), ("PullRequest", fork, False, "False", False),
            ("Manual", "other/sonic-buildimage", True, "", False),
        ):
            with self.subTest(reason=reason, repository=repo, opt_in=enabled, fork=is_fork):
                context = {"variables['Build.Reason']": reason, "variables['Build.Repository.Name']": repo,
                           "variables['System.PullRequest.IsFork']": is_fork, "parameters.BAZEL_VS_T0": enabled}
                self.assertEqual(condition_value(opt_in.removeprefix("${{ if ").removesuffix(" }}"), context), expected)
        stages = {stage["stage"]: stage for stage in pipeline["stages"] if "stage" in stage}
        self.assertEqual(stages["CacheKeyLint"]["condition"],
                         "eq(variables['Build.Reason'], 'PullRequest')")
        self.assertIs(stages["VulnScan"]["condition"], False)

    def test_only_one_producer_runs_after_selection(self):
        """Only a verified upstream tag or an explicit manual selection can enable import."""
        pipeline = yaml.safe_load((ROOT / "azure-pipelines.yml").read_text())
        template = yaml.safe_load((ROOT / ".azure-pipelines/bazel-vs-t0.yml").read_text())
        select, imported = template["stages"]
        builds = [s for s in pipeline["stages"] if s.get("stage") in ("BuildVS", "Build")]
        self.assertEqual({s["dependsOn"] for s in [imported, *builds]}, {select["stage"]})
        job, = select["jobs"]
        step = job["steps"][-1]
        output = f"{job['job']}.{step['name']}.repository"
        self.assertIn("variable=repository;isOutput=true", step["bash"])
        self.assertIn('--pull-request "$SYSTEM_PULLREQUEST_PULLREQUESTNUMBER"', step["bash"])
        self.assertIn('--revision "$BUILD_SOURCEVERSION"', step["bash"])
        fork, upstream = "securely1g/sonic-buildimage", "sonic-net/sonic-buildimage"
        for result, selected, manual, make, use in (
            ("Succeeded", upstream, "none", False, True), ("Succeeded", fork, "none", False, False), ("Succeeded", "none", "none", True, False),
            ("Succeeded", "", "none", False, False), ("Failed", "", "none", False, False),
            ("Canceled", "", "none", False, False), ("Skipped", "", "none", True, False),
            ("Skipped", "", upstream, False, True),
        ):
            context = {"dependencies.SelectVSProducer.result": result,
                       f"dependencies.SelectVSProducer.outputs['{output}']": selected,
                       f"stageDependencies.SelectVSProducer.{job['job']}.outputs['{step['name']}.repository']": selected,
                       "variables['explicitVsProducer']": manual}
            with self.subTest(result=result, selected=selected, manual=manual):
                self.assertTrue(all(condition_value(s["condition"], context) == make for s in builds))
                self.assertEqual(condition_value(imported["condition"], context), use)
                if use:
                    self.assertEqual(condition_value(imported["variables"]["diskProducerRepository"], context),
                                     selected or manual)

    def test_import_publishes_the_verified_vs_and_vpp_groups_for_this_build(self):
        """Both ElasticTest artifact names must contain their target/ trees from the same verified release."""
        pipeline = yaml.safe_load((ROOT / "azure-pipelines.yml").read_text())
        entry = next(s for s in pipeline["stages"] if s.get("template") == ".azure-pipelines/bazel-vs-t0.yml")
        template = yaml.safe_load((ROOT / entry["template"]).read_text())
        _, stage = template["stages"]
        wait_job, job = stage["jobs"]
        self.assertEqual(job["dependsOn"], wait_job["job"])
        wait_step = wait_job["steps"][-1]
        self.assertIn("--wait-only", wait_step["bash"])
        for step in (wait_step, job["steps"][2]):
            self.assertIn('"${SYSTEM_PULLREQUEST_ISFORK:-}" == False', step["bash"])
        wait_minutes = int(wait_step["bash"].split("--wait-minutes ")[1].split()[0])
        self.assertGreater(wait_minutes, 900)
        self.assertLess(wait_minutes, wait_job["timeoutInMinutes"])
        self.assertEqual(job["strategy"]["matrix"], {"vs": {"imageGroup": "vs"}, "vpp": {"imageGroup": "vpp"}})
        checkout, ptf_guard, download, publish = job["steps"]
        self.assertEqual(checkout["checkout"], "self")
        self.assertGreaterEqual(checkout["fetchDepth"], 2)
        self.assertIn("git diff", ptf_guard["bash"])
        self.assertEqual(download["env"]["PRODUCER_REPOSITORY"], "$(diskProducerRepository)")
        self.assertIn("import_vs_disk.py", download["bash"])
        self.assertNotRegex(download["bash"], r"\b(?:make|bazel(?:isk)?\s+build)\b")
        self.assertIn('--revision "$BUILD_SOURCEVERSION"', download["bash"])
        wait = int(download["bash"].split("--wait-minutes ")[1].split()[0])
        self.assertGreater(wait, 0)
        self.assertLess(wait, job["timeoutInMinutes"])
        self.assertIn('--group "$IMAGE_GROUP"', download["bash"])
        self.assertEqual(download["env"]["IMAGE_GROUP"], "$(imageGroup)")
        self.assertIn('--output "$BUILD_ARTIFACTSTAGINGDIRECTORY/target"', download["bash"])
        self.assertEqual(publish["artifact"], "sonic-buildimage.$(imageGroup)")
        self.assertEqual(publish["publish"], "$(Build.ArtifactStagingDirectory)")

    def test_import_and_legacy_build_use_the_same_impacted_area_matrix(self):
        """The normal topology and script selectors should test the imported products without another image build."""
        pipeline = yaml.safe_load((ROOT / "azure-pipelines.yml").read_text())
        parameters = {p["name"]: p for p in pipeline["parameters"]}
        self.assertIs(parameters["BAZEL_VS_T0"]["default"], False)
        stages = {s["stage"]: s for s in pipeline["stages"] if "stage" in s}
        test = stages["Test"]
        self.assertCountEqual(test["dependsOn"], ["ImportBazelVS", "BuildVS"])
        for make_result, import_result, skip, canceled, expected in (
            ("Skipped", "Succeeded", "", False, True), ("Skipped", "Failed", "", False, False),
            ("Skipped", "SucceededWithIssues", "", False, False), ("Succeeded", "Succeeded", "", False, False),
            ("Succeeded", "Skipped", "NO", False, True), ("SucceededWithIssues", "Skipped", "", False, True),
            ("Succeeded", "Skipped", "YES", False, False), ("Failed", "Skipped", "", False, False),
            ("Skipped", "Skipped", "", False, False), ("Skipped", "Succeeded", "", True, False),
            ("Succeeded", "Skipped", "", True, False),
        ):
            with self.subTest(make=make_result, image=import_result, skip=skip, canceled=canceled):
                context = {"dependencies.BuildVS.result": make_result, "dependencies.ImportBazelVS.result": import_result,
                           "dependencies.BuildVS.outputs['vs.SetVar.SKIP_VSTEST']": skip, "canceled": canceled}
                self.assertEqual(condition_value(test["condition"], context), expected)
        jobs = test["jobs"]
        vstest = next(job for job in jobs if job.get("displayName") == "vstest")
        self.assertIs(vstest["condition"], False)
        matrix, = [job for job in jobs if "template" in job]
        self.assertEqual(matrix["template"], ".azure-pipelines/pr_test_template.yml@sonic-mgmt")
        args = matrix["parameters"]
        self.assertEqual(args["CHECKOUT_SONIC_MGMT"], "${{ parameters.CHECKOUT_SONIC_MGMT }}")
        self.assertEqual(args["PTF_MODIFIED"], "$(PTF_MODIFIED)")
        self.assertEqual(args["PTF_IMAGE_TAG"], "$(PTF_IMAGE_TAG)")
        for name in ("INCLUDE_JOBS", "IMPACT_AREA_INFO", "OVERRIDE_PARAMS", "SCRIPTS"):
            self.assertNotIn(name, args)
        variables = {v["name"]: v for v in test["variables"] if "name" in v}
        self.assertIn("PublishAndSetPtfTag.PTF_MODIFIED", variables["PTF_MODIFIED"]["value"])
        self.assertTrue(variables["PTF_MODIFIED"]["value"].endswith("'False') ]"))
        on_pr = "${{ if eq(variables['Build.Reason'], 'PullRequest') }}"
        self.assertEqual(variables["PTF_IMAGE_TAG"][on_pr]["value"], "latest")
        for imported in (False, True):
            context = {"stageDependencies.ImportBazelVS.wait_for_github.result": "Succeeded" if imported else "",
                       "variables['Build.BuildId']": "123", "resources.repositories['sonic-mgmt'].version": "abc"}
            for parameter, import_value in (("KVM_BUILD_ID", "123"), ("MGMT_COMMIT_HASH", "abc"),
                                            ("EXPECTED_RESULT", "SUCCESS")):
                with self.subTest(imported=imported, parameter=parameter):
                    variable = args[parameter].removeprefix("$(").removesuffix(")")
                    self.assertEqual(condition_value(variables[variable]["value"], context),
                                     import_value if imported else "")

    def test_import_rejects_changed_ptf_inputs_and_an_unavailable_diff_base(self):
        """The imported-image route must not substitute a published PTF image for a changed PR image."""
        template = yaml.safe_load((ROOT / ".azure-pipelines/bazel-vs-t0.yml").read_text())
        stage = next(s for s in template["stages"] if s["stage"] == "ImportBazelVS")
        job = next(j for j in stage["jobs"] if j["job"] == "import_images")
        step = next(s for s in job["steps"] if "ptf_inputs=" in s.get("bash", ""))
        self.assertIn("eq(variables['Build.Reason'], 'PullRequest')", step["condition"])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            git = self.init_repository(work)

            def validate():
                return subprocess.run(["bash", "-c", step["bash"]], cwd=work,
                                      env=dict(os.environ, BUILD_SOURCEVERSION=git("rev-parse", "HEAD").strip()),
                                      capture_output=True, text=True)

            # A shallow or missing parent prevents determining whether PTF changed.
            self.assertNotEqual(validate().returncode, 0)
            for name, succeeds in (("installer.txt", True), ("dockers/docker-ptf/Dockerfile.j2", False),
                                   ("platform/vs/docker-ptf.mk", False)):
                path = work / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("modified")
                git("add", name)
                git("commit", "--quiet", "-m", name)
                result = validate()
                self.assertEqual(result.returncode == 0, succeeds, name)
                if not succeeds:
                    self.assertIn("PTF", result.stdout)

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
            command = ["bash", "-e", "-c", 'source "$1"; sonic_get_version', "bash", ROOT / "functions.sh"]
            env = os.environ.copy()
            env.pop("BUILD_TIMESTAMP", None)
            self.assertEqual(subprocess.check_output(command, cwd=work, env=env, text=True).strip(), "fixture")
            (work / "MODULE.bazel").write_text("modified\n")
            env["BUILD_TIMESTAMP"] = "custom"
            self.assertEqual(subprocess.check_output(command, cwd=work, env=env, text=True).strip(),
                             "fixture-dirty-custom")

    def test_normal_azure_pr_builds_the_vs_disk_and_ptf_with_make(self):
        """Run the ordinary VS build step with a recording Make, with and without debug."""
        template = yaml.safe_load((ROOT / ".azure-pipelines/azure-pipelines-build.yml").read_text())
        steps = template["jobs"][0]["parameters"]["buildSteps"]
        build = next(step["bash"] for step in steps if step.get("displayName") == "Build sonic image")
        for debug in ("yes", "no"):
            with self.subTest(debug=debug), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                (work / "target").mkdir()
                variables = {"GROUP_NAME": "vs", "PLATFORM_ARCH": "amd64", "dbg_image": debug,
                             "asan_image": "no", "K8S_MASTER_CHANGED": "NO", "Build.Reason": "PullRequest"}
                script = build
                for name, value in variables.items():
                    script = script.replace(f"$({name})", value)
                record_make = """
make() {
    echo "$*" >> calls
    for arg in "$@"; do
        case "$arg" in target/*) touch "$arg" ;; esac
    done
}
"""
                subprocess.run(["bash", "-c", record_make + script], cwd=work,
                               env=dict(os.environ, BUILD_OPTIONS=""), check=True, capture_output=True)
                calls = (work / "calls").read_text().splitlines()
                options = "ENABLE_SBOM=y ENABLE_SOURCE_ARCHIVE=y"
                expected = [f"{options} target/docker-sonic-vs.gz target/sonic-vs.img.gz",
                            f"{options} target/docker-ptf.gz"]
                if debug == "yes":
                    expected.insert(0, f"{options} INSTALL_DEBUG_TOOLS=y target/sonic-vs.img.gz")
                self.assertEqual(calls, expected)
                self.assertEqual((work / "target/sonic-vs-dbg.img.gz").exists(), debug == "yes")

    def test_normal_azure_kubernetes_disk_trigger(self):
        """Make builds the Kubernetes disk when the Kubernetes master entry script changes."""
        template = yaml.safe_load((ROOT / ".azure-pipelines/template-skipvstest.yml").read_text())
        steps = next(iter(template["steps"][0].values()))
        script = next(step["script"] for step in steps if "K8S_MASTER_CHANGED" in step["script"])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            git = self.init_repository(work)
            git("update-ref", "refs/remotes/origin/target", "HEAD")
            command = ["bash", "-c", script.replace("$(System.PullRequest.TargetBranchName)", "target")]
            for name, changed in (("MODULE.bazel", "NO"),
                                  ("files/image_config/kubernetes/kubernetes_master_entrance.sh", "YES")):
                path = work / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("modified\n")
                git("add", name)
                git("commit", "--quiet", "-m", name)
                result = subprocess.run(command, cwd=work, text=True, capture_output=True, check=True)
                self.assertIn(f"K8S_MASTER_CHANGED;]{changed}", result.stdout)

    def test_disk_sbom_attests_the_published_disk(self):
        """The native disk inventory and provenance describe the package's own disk bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            scripts = work / "scripts"
            scripts.mkdir()
            shutil.copyfile(ROOT / "scripts/sbom_emit_provenance.py", scripts / "sbom_emit_provenance.py")
            scan = scripts / "build_sbom.sh"
            scan.write_text('''#!/bin/sh
set -eu
artifact="$TARGET_PATH/$SBOM_TARGET_ARTIFACT"
printf '{"metadata": {"component": {"name": "sonic-vs"}}}' > "$artifact.cdx.json"
echo spdx > "$artifact.spdx.json"
python3 scripts/sbom_emit_provenance.py --bin "$artifact"
''')
            scan.chmod(0o755)
            (work / "store").write_text('{"images": []}')
            (work / "catalog").write_text('{"containers": {}}')
            disk = work / "sonic-vs.img.gz"
            disk.write_bytes(b"fixture")
            label = "//tools/bazel/image/vs:sonic-vs.img.gz"
            command = ["python3", ROOT / "tools/bazel/ci/vs_disk_metadata.py", "--disk", disk,
                       "--bazel-target", label, "--store", "store", "--execroot", ".", "--catalog", "catalog",
                       "--squashfs", "fixture", "--unsquashfs", "/bin/true"]
            subprocess.run(command, cwd=work, env=dict(os.environ, ENABLE_SBOM="y", SBOM_FORMAT="both"),
                           check=True)
            self.assertEqual((work / (disk.name + ".dockers")).read_text(), "")
            for suffix in (".cdx.json", ".spdx.json"):
                self.assertTrue((work / (disk.name + suffix)).is_file())
            evidence = json.loads((work / (disk.name + ".intoto.json")).read_text())
            self.assertEqual(evidence["subject"], [{"name": disk.name,
                                                   "digest": {"sha256": hashlib.sha256(b"fixture").hexdigest()}}])
            self.assertEqual(evidence["predicate"]["buildDefinition"]["externalParameters"]["bazelTarget"], label)


if __name__ == "__main__":
    unittest.main()
