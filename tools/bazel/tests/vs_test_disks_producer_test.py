"""Exercise the VS installer's handoff to the three disk artifacts consumed by Azure."""

from contextlib import ExitStack
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import mock_open, patch

import yaml

from tools.bazel.ci import build_vs_test_disks


ROOT = Path(__file__).resolve().parents[3]


def write_docker_save(path, members):
    with tarfile.open(path, "w:gz") as archive:
        for name, data in members:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))


def frr_config_fixture(path, *, debug=False):
    # Keep distinct bytes (including whitespace) for the two build variants.
    config = json.dumps({"rootfs": {"type": "layers", "diff_ids": []}, "debug": debug}, indent=2).encode() + b"\n"
    digest = hashlib.sha256(config).hexdigest()
    config_name = f"blobs/sha256/{digest}" if debug else f"{digest}.json"
    write_docker_save(path, [(config_name, config), ("manifest.json", json.dumps([{"Config": config_name}]).encode())])
    return "sha256:" + digest


class VsTestDisksProducerTest(unittest.TestCase):
    def test_vpp_frr_id_matches_the_variant_in_the_installers_docker_list(self):
        """Both archives may exist in the workspace. Only the installed FRR config identifies the guest image."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            listing = target / "sonic-vpp.bin.dockers"
            variants = {name: frr_config_fixture(target / name, debug=debug) for name, debug in
                        (("docker-fpm-frr.gz", False), ("docker-fpm-frr-dbg.gz", True))}
            for name, expected in variants.items():
                with self.subTest(name=name):
                    listing.write_text(f"target/docker-syncd-vpp.gz\ntarget/{name}\n")
                    self.assertEqual(build_vs_test_disks.vpp_frr_image_id(target), expected)
            for entries in ([], ["target/docker-fpm-frr.gz"] * 2, ["target/" + name for name in variants],
                            ["../target/docker-fpm-frr.gz"]):
                with self.subTest(entries=entries):
                    listing.write_text("\n".join(entries))
                    with self.assertRaisesRegex(ValueError, "exactly one FRR archive"):
                        build_vs_test_disks.vpp_frr_image_id(target)

    def test_vpp_rejects_missing_or_malformed_selected_archive_metadata(self):
        """A missing archive or ambiguous manifest must fail before Bazel starts a VPP boot."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            path = target / "docker-fpm-frr.gz"
            (target / "sonic-vpp.bin.dockers").write_text("target/docker-fpm-frr.gz\n")
            with self.assertRaises(FileNotFoundError):
                build_vs_test_disks.vpp_frr_image_id(target)
            config = b'{"rootfs":{}}'
            for manifest, members in (
                ([], []), ([{}, {}], []), ([{}], []),
                ([{"Config": "../escape"}], []), ([{"Config": "missing"}], []),
                ([{"Config": "config"}], [("config", b"invalid JSON")]),
                ([{"Config": "config"}], [("config", b"{}")]),
                ([{"Config": "config"}], [("config", config), ("config", config)]),
            ):
                with self.subTest(manifest=manifest, members=members):
                    write_docker_save(path, [("manifest.json", json.dumps(manifest).encode()), *members])
                    with self.assertRaises(ValueError):
                        build_vs_test_disks.vpp_frr_image_id(target)

    def test_missing_or_directly_accessible_device_keeps_the_regular_runner(self):
        for error in (None, FileNotFoundError(errno.ENOENT, "missing"), PermissionError(errno.EPERM, "policy")):
            with self.subTest(error=error), patch("builtins.open", mock_open()) as device, \
                    patch.object(subprocess, "run") as run:
                device.side_effect = error
                self.assertEqual(build_vs_test_disks.runner_kvm_prefix(), [])
                run.assert_not_called()

    def test_only_the_device_owning_kvm_group_can_be_added_to_the_runner(self):
        with ExitStack() as stack:
            stack.enter_context(patch("builtins.open", side_effect=PermissionError(errno.EACCES, "denied")))
            stack.enter_context(patch.multiple(os, getuid=lambda: 1000, geteuid=lambda: 1000,
                                              getgid=lambda: 1001, getegid=lambda: 1001,
                                              getgroups=lambda: [7, 27]))
            group = stack.enter_context(patch.object(build_vs_test_disks.grp, "getgrnam",
                                                     return_value=SimpleNamespace(gr_gid=108)))
            device = stack.enter_context(patch.object(os, "stat"))
            run = stack.enter_context(patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=0)))
            for mode, owner in ((stat.S_IFREG, 108), (stat.S_IFLNK, 108), (stat.S_IFCHR, 0)):
                device.return_value = SimpleNamespace(st_mode=mode, st_gid=owner)
                self.assertEqual(build_vs_test_disks.runner_kvm_prefix(), [])
            run.assert_not_called()

            device.return_value = SimpleNamespace(st_mode=stat.S_IFCHR, st_gid=108)
            prefix = build_vs_test_disks.runner_kvm_prefix()
            self.assertEqual(prefix, [
                "/usr/bin/sudo", "-n", "--", "/usr/bin/setpriv", "--reuid=1000", "--regid=1001",
                "--groups=7,27,108", "--no-new-privs", "--bounding-set=-all", "--inh-caps=-all",
                "--ambient-caps=-all", "--",
            ])
            group.assert_called_with("kvm")
            argv, = run.call_args.args
            self.assertEqual(argv[:-1], [*prefix, "/usr/bin/python3", "-I", "-c"])
            self.assertIn("0xAE00", argv[-1])
            self.assertIn("0xAE01", argv[-1])
            self.assertEqual(run.call_args.kwargs["env"], {"PATH": os.defpath})

            # A VM creation refusal, or a runner without sudo, keeps normal QMP detection.
            run.return_value = SimpleNamespace(returncode=1)
            self.assertEqual(build_vs_test_disks.runner_kvm_prefix(), [])
            run.side_effect = FileNotFoundError()
            self.assertEqual(build_vs_test_disks.runner_kvm_prefix(), [])

    def test_only_opted_in_disk_builds_use_the_group_and_restore_the_runner_environment(self):
        with patch.object(build_vs_test_disks, "runner_kvm_prefix") as prefix, patch.object(subprocess, "run") as run:
            build_vs_test_disks.run_disk_build(["bazel", "--batch"], False)
            prefix.assert_not_called()
            run.assert_called_once_with(["bazel", "--batch"], check=True)

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "HOME": directory, "SONIC_BAZEL_CACHE_SOURCE": directory + "/cache", "PATH": os.defpath,
        }, clear=True), patch.object(build_vs_test_disks, "runner_kvm_prefix", return_value=["/usr/bin/env", "--"]):
            # Exercise the child process exactly as it runs after setpriv drops privileges.
            check = ("import os, pathlib, sys\n"
                     "assert os.environ['SONIC_BAZEL_CACHE_SOURCE'] == sys.argv[1] + '/cache'\n"
                     "pathlib.Path(os.environ['HOME'], 'output').touch()")
            build_vs_test_disks.run_disk_build([sys.executable, "-I", "-c", check, directory], True)
            self.assertEqual((Path(directory) / "output").stat().st_uid, os.getuid())

    def test_only_the_configured_same_repository_pr_or_explicit_dispatch_selects_branch_builds(self):
        job = yaml.safe_load((ROOT / ".github/workflows/bazel-oci.yml").read_text())["jobs"]["vs_container"]
        select = next(step for step in job["steps"] if step["name"] == "Select the Azure VS test disks")
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", job["if"])
        self.assertEqual(select["env"]["T0_PR_BRANCH"], "${{ vars.BAZEL_VS_T0_PR_BRANCH }}")
        self.assertEqual(select["env"]["PR_SOURCE_REPOSITORY"], "${{ github.event.pull_request.head.repo.full_name }}")
        self.assertEqual(select["env"]["DISPATCH_T0"], "${{ inputs.t0_disk }}")
        repository = "sonic-net/sonic-buildimage"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "env"
            fork = "example/sonic-buildimage"
            for event, repo, source, head, configured, dispatch, expected in [
                ("pull_request", repository, repository, "pilot", "pilot", "", 1),
                ("pull_request", repository, fork, "pilot", "pilot", "", 0),
                ("pull_request", fork, fork, "pilot", "pilot", "", 0),
                ("pull_request", repository, repository, "Pilot", "pilot", "", 0),
                ("pull_request", repository, repository, "pilot", "", "", 0),
                ("push", repository, repository, "pilot", "pilot", "", 0),
                ("workflow_dispatch", repository, "", "", "", "true", 1),
                ("workflow_dispatch", repository, "", "", "", "false", 0),
                ("workflow_dispatch", fork, "", "", "", "true", 0),
            ]:
                with self.subTest(event=event, source=source, head=head, configured=configured, dispatch=dispatch):
                    output.unlink(missing_ok=True)
                    subprocess.run(["bash", "-eu", "-c", select["run"]], check=True, env={
                        "GITHUB_ENV": str(output), "GITHUB_EVENT_NAME": event, "GITHUB_REPOSITORY": repo,
                        "PR_SOURCE_REPOSITORY": source, "GITHUB_HEAD_REF": head, "T0_PR_BRANCH": configured,
                        "DISPATCH_T0": dispatch, "NEW_TAG": "false",
                    })
                    self.assertEqual(output.read_text(), f"SONIC_VS_T0_DISK={expected}\n")

    def test_new_upstream_merge_tag_starts_the_disk_jobs(self):
        """A branch, moved tag, fork or mismatched SHA cannot authorize privileged disk jobs."""
        config = yaml.load((ROOT / ".github/workflows/bazel-oci.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(config["on"]["push"]["tags"], ["bazel-t0-*", "!bazel-t0-pr-*"])
        jobs = config["jobs"]
        select = next(s for s in jobs["checks"]["steps"] if s.get("name") == "Select the Azure VS test disks")
        for job in ("vs_container", "vpp_test_disk"):
            self.assertIn("needs.checks.outputs.azure_test_images == '1'", jobs[job]["if"])
        for guard in ("github.event.created", "!github.event.deleted", "github.event.after == github.sha"):
            self.assertIn(guard, jobs["checks"]["if"])
            self.assertIn(guard, select["env"]["NEW_TAG"])
        sha = "a" * 40
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "env"
            env = dict(GITHUB_ENV=str(output), GITHUB_EVENT_NAME="push", NEW_TAG="true",
                       GITHUB_REPOSITORY="sonic-net/sonic-buildimage", GITHUB_SHA=sha,
                       GITHUB_REF=f"refs/tags/bazel-t0-{sha}")
            for changes in ({}, {"GITHUB_REF": f"refs/heads/bazel-t0-{sha}"},
                            {"GITHUB_REF": f"refs/tags/bazel-t0-pr-42-{sha}"},
                            {"GITHUB_REF": f"refs/tags/bazel-t0-{sha.upper()}"},
                            {"NEW_TAG": "false"}, {"GITHUB_SHA": "b" * 40},
                            {"GITHUB_REPOSITORY": "fork/sonic-buildimage"}):
                with self.subTest(changes=changes):
                    output.unlink(missing_ok=True)
                    subprocess.run(["bash", "-eu", "-c", select["run"]], check=True, env=dict(env, **changes))
                    self.assertEqual(output.read_text(), f"SONIC_VS_T0_DISK={int(not changes)}\n")

    def test_build_uses_one_installer_and_uploads_each_verified_disk_separately(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/bazel-oci.yml").read_text())
        job = workflow["jobs"]["vs_container"]
        build = next(step for step in job["steps"] if step["name"] == "Install and boot the VS test disks")
        self.assertEqual(build["if"], "env.SONIC_VS_T0_DISK == '1'")
        self.assertNotIn("sonic-slave-run", build["run"])
        self.assertIn("python3 -B -m tools.bazel.ci.build_vs_test_disks --try-runner-kvm-group", build["run"])
        disks = {1: "sonic-vs.img.gz", 4: "sonic-4asic-vs.img.gz", 6: "sonic-6asic-vs.img.gz"}
        for asics, filename in disks.items():
            step_id = f"vs_disk_{asics}_upload"
            upload = next(step for step in job["steps"] if step.get("id") == step_id)
            self.assertEqual(upload["if"], build["if"])
            self.assertEqual(upload["with"]["name"], filename)
            self.assertIs(upload["with"]["archive"], False)
            path = Path(upload["with"]["path"])
            self.assertEqual(path.parts[-4:], ("artifacts", "vs-disks", f"{asics}asic", filename))
            self.assertEqual(upload["with"]["if-no-files-found"], "error")
            self.assertIs(upload["with"]["overwrite"], True)
            for field in ("id", "digest"):
                self.assertEqual(job["outputs"][f"vs_disk_{asics}_{field}"],
                                 "${{ steps." + step_id + ".outputs.artifact-" + field + " }}")

        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / "artifacts/vs").mkdir(parents=True)
            (work / "target").mkdir()
            installer = work / "target/sonic-vs.bin"
            installer.write_bytes(b"installer from the VS job")
            revision = "a" * 40
            (work / "artifacts/vs/build-revision.txt").write_text(revision + "\n")
            for name in ("make", "docker"):
                command = work / name
                command.write_text("#!/bin/sh\necho 'Unexpected container/build invocation' >&2\nexit 99\n")
                command.chmod(0o755)
            bazel = work / "bazel"
            bazel.write_text("#!" + sys.executable + "\n" + """
import json, os, pathlib, sys
args = sys.argv[1:]
startup = args[:args.index("build")]
assert "--batch" in startup
assert "--experimental_convenience_symlinks=ignore" in args
output_base, = [arg.split("=", 1)[1] for arg in startup if arg.startswith("--output_base=")]
events, = [arg.split("=", 1)[1] for arg in args if arg.startswith("--build_event_json_file=")]
assert pathlib.Path(output_base).parent == pathlib.Path(events).parent
cache = pathlib.Path(os.environ["SONIC_BAZEL_CACHE_SOURCE"])
assert pathlib.Path(output_base).parents[1] == cache
assert pathlib.Path(os.environ["BAZELISK_HOME"]) == cache / "bazelisk"
seen = pathlib.Path("seen-output-bases")
previous = seen.read_text().splitlines() if seen.exists() else []
assert output_base not in previous, "The boot action must not reuse an incremental action cache"
with seen.open("a") as stream:
    stream.write(output_base + "\\n")
vpp = os.environ.get("EXPECT_VPP") == "1"
assert ("--//tools/bazel/image/vs:kvm_installer=//:target/sonic-vs.bin" in args) == (not vpp)
assert "--//tools/bazel/image/vs:kvm_probe_acceleration=true" in args
assert ("--//tools/bazel/image/vs:kvm_require_docker_bundle=true" in args) == (not vpp)
image_ids = [arg.split("=", 1)[1] for arg in args if arg.startswith("--//tools/bazel/image/vs:kvm_expected_frr_id=")]
assert image_ids == ([os.environ["EXPECTED_FRR_ID"]] if vpp else [])
assert "--remote_cache=grpc://cache.test" in args and "--jobs=2" in args
assert "--remote_upload_local_results=false" in args
assert "--experimental_remote_downloader=grpc://cache.test" in args
cache = pathlib.Path(os.environ["SONIC_BAZEL_CACHE_SOURCE"])
assert "--repository_cache=" + str(cache / "repository_cache") in args
disk_caches = [arg for arg in args if arg.startswith("--disk_cache=")]
assert disk_caches[-1] == ("--disk_cache=" if os.environ.get("NO_DISK_CACHE") else
                           "--disk_cache=" + str(cache / "disk_cache"))
# Extracted repositories can contain absolute links into the slave or an old
# output base. Each boot owns its extracted repositories alongside its output base.
contents_caches = [arg for arg in args if arg.startswith("--repo_contents_cache=")]
assert contents_caches == ["--repo_contents_cache=" + str(pathlib.Path(output_base).parent / "repos")]
assert "--distdir=" + str(cache / "distdir/ape-1.0.1") in args
assert "--distdir=" + str(cache / "distdir/rules_gzip-1.0.0") in args
assert not any("=/bazel_cache" in arg or "=/bazel_repo_contents_cache" in arg for arg in args)
assert args.count("build") == 1
names = ("sonic-vpp.img.gz",) if vpp else ("sonic-vs.img.gz", "sonic-4asic-vs.img.gz", "sonic-6asic-vs.img.gz")
labels = {arg for arg in args if arg.startswith("//")}
package = "//tools/bazel/image/vpp:" if vpp else "//tools/bazel/image/vs:"
assert labels == {package + name for name in names}
installer = pathlib.Path("target/sonic-vpp.bin" if vpp else "target/sonic-vs.bin")
payload = installer.read_bytes()
mode = os.environ.get("BAZEL_RESULT", "success")
if mode == "failed-action":
    print("QEMU accelerator probe failed", file=sys.stderr)
    sys.exit(1)
if os.environ.get("MUTATE_INSTALLER"):
    installer.write_bytes(b"unexpected replacement")
pathlib.Path(output_base).mkdir()
with open(events, "w") as stream:
    for label in sorted(labels):
        name = label.split(":")[1]
        if name == os.environ.get("OMIT_OUTPUT"):
            continue
        output = pathlib.Path(output_base) / name
        output.write_bytes(name.encode() + b":" + payload)
        print(json.dumps({"id": {"targetCompleted": {"label": label}}, "completed": {
            "success": mode != "failed-event", "outputGroup": [{"name": "default", "inlineFiles": [
                {"uri": output.as_uri()}]}]}}), file=stream)
""")
            bazel.chmod(0o755)
            env = dict(PATH=str(work) + os.pathsep + os.defpath, PYTHONPATH=str(ROOT), GITHUB_SHA=revision,
                       BAZEL=str(bazel), BAZEL_CONTAINER_ARGS=(
                           "--jobs=2 --repo_contents_cache=/bazel_repo_contents_cache "
                           "--experimental_remote_downloader=grpc://cache.test "
                           "--distdir=/bazel_cache/distdir/ape-1.0.1 "
                           "--distdir=/bazel_cache/distdir/rules_gzip-1.0.0"),
                       SONIC_BAZEL_REMOTE_CACHE="grpc://cache.test", SONIC_BAZEL_REMOTE_UPLOAD="n",
                       SONIC_BAZEL_CACHE_SOURCE=str(work / "runner cache"),
                       SONIC_BAZEL_REPO_CONTENTS_SOURCE=str(work / "runner repo contents"))
            def run(**overrides):
                settings = {key: value for key, value in dict(env, **overrides).items() if value is not None}
                return subprocess.run(["bash", "-c", build["run"]], cwd=work, env=settings,
                                      capture_output=True, text=True)

            result = run(GITHUB_SHA="b" * 40)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((work / "seen-output-bases").exists())
            result = run(SONIC_BAZEL_CACHE_SOURCE=None)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SONIC_BAZEL_CACHE_SOURCE", result.stderr)
            self.assertFalse((work / "seen-output-bases").exists())
            published = work / "artifacts/vs-disks"
            for mode in ("failed-action", "failed-event"):
                with self.subTest(mode=mode):
                    result = run(BAZEL_RESULT=mode)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(published.exists())
                    if mode == "failed-action":
                        self.assertIn("QEMU accelerator probe failed", result.stderr)
            result = run(OMIT_OUTPUT=disks[6])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Missing Bazel archive outputs", result.stderr)
            self.assertFalse(published.exists())

            for extra in (
                {},
                {"SONIC_BAZEL_REPO_CONTENTS_SOURCE": None},
                {"BAZEL_CONTAINER_ARGS": env["BAZEL_CONTAINER_ARGS"].replace(
                    "--repo_contents_cache=/bazel_repo_contents_cache", "")},
                {"NO_DISK_CACHE": "1", "BAZEL_CONTAINER_ARGS": env["BAZEL_CONTAINER_ARGS"] +
                 " --repo_contents_cache=/old/output-base/repos --disk_cache="},
            ):
                with self.subTest(extra=extra):
                    result = run(**extra)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    for asics, name in disks.items():
                        artifact = published / f"{asics}asic"
                        self.assertEqual({p.name for p in artifact.iterdir()}, {name})
                        self.assertEqual((artifact / name).read_bytes(), name.encode() + b":" + installer.read_bytes())
                    # A subsequent failed build cannot replace a previously verified disk.
                    self.assertNotEqual(run(BAZEL_RESULT="failed-action").returncode, 0)
                    for asics, name in disks.items():
                        self.assertEqual((published / f"{asics}asic" / name).read_bytes(),
                                         name.encode() + b":" + installer.read_bytes())
                    shutil.rmtree(published)

            result = run(MUTATE_INSTALLER="1")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("FAILED", result.stdout)

            # The VPP target references its platform-specific installer directly in BUILD.
            vpp = work / "target/sonic-vpp.bin"
            vpp.write_bytes(b"installer from the VPP job")
            vpp.with_suffix(".bin.dockers").write_text("target/docker-fpm-frr.gz\n")
            frr_id = frr_config_fixture(work / "target/docker-fpm-frr.gz")
            result = subprocess.run(
                [sys.executable, "-B", "-m", "tools.bazel.ci.build_vs_test_disks", "--vpp", "--try-runner-kvm-group"],
                cwd=work, capture_output=True, text=True,
                env=dict(env, EXPECT_VPP="1", EXPECTED_FRR_ID=frr_id, BAZELISK_HOME=str(work / "runner cache/bazelisk")),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((work / "target/sonic-vpp.img.gz").read_bytes(), b"sonic-vpp.img.gz:" + vpp.read_bytes())
