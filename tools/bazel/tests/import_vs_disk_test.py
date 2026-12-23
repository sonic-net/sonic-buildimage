"""Verify raw VS and VPP test images and previously published standalone T0 disks."""

from contextlib import redirect_stdout
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
import import_vs_disk as importer


class ImportDiskTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.target = Path(temp.name) / "target"
        self.repo = "example/sonic-buildimage"
        self.revision = "a" * 40
        self.disk = gzip.compress(b"fixture: boot-verified qcow2", mtime=0)
        self.receipt = {"run_id": 13, "run_attempt": 2, "artifact_id": 47,
                        "revision": self.revision, "repository": self.repo}
        self.run = {"id": 13, "repository": {"id": 5, "full_name": self.repo},
                    "head_repository": {"id": 5}, "path": importer.WORKFLOW,
                    "event": "workflow_dispatch", "status": "completed", "conclusion": "success",
                    "run_attempt": 2, "head_sha": self.revision, "head_branch": f"bazel-t0-{self.revision}"}
        self.job = {"name": importer.JOB, "id": 31, "conclusion": "success",
                    "steps": [{"name": name, "conclusion": "success"} for name in importer.STEPS]}
        self.upload = next(step for step in self.job["steps"] if step["name"] == importer.UPLOAD_STEP)
        self.upload.update(started_at="2026-12-02T08:43:43Z", completed_at="2026-12-02T08:44:12Z")
        self.artifact = {"id": 47, "name": importer.ARTIFACT, "expired": False,
                         "created_at": "2026-12-02T08:44:12Z",
                         "workflow_run": {"id": 13, "head_sha": self.revision, "repository_id": 5}}
        self.merge = {}
        self.jobs = [self.job]
        self.make_zip()

    def make_zip(self, revision=None, disk_sha=None):
        stream = io.BytesIO()
        with ZipFile(stream, "w") as bundle:
            bundle.writestr(importer.DISK, self.disk)
            bundle.writestr("revision.txt", (revision or self.revision) + "\n")
            sha = disk_sha or hashlib.sha256(self.disk).hexdigest()
            bundle.writestr("SHA256SUMS", f"{sha}  sonic-vs.img.gz\n")
            bundle.writestr("../unrelated", "never extracted")
        self.zip = stream.getvalue()
        self.artifact.update(digest="sha256:" + hashlib.sha256(self.zip).hexdigest(), size_in_bytes=len(self.zip))

    def run_import(self, *, missing_asset=None, artifacts=None, wait_minutes=0, parts=None, pull_request=None):
        prefix = f"https://api.github.com/repos/{self.repo}/actions/runs/13"
        reply = {prefix: self.run, prefix + "/attempts/2/jobs?per_page=100": {"jobs": self.jobs, "total_count": len(self.jobs)},
                 prefix + "/artifacts?name=sonic-vs-t0-amd64&per_page=100": {
                     "artifacts": [self.artifact] if artifacts is None else artifacts}}
        release = f"https://github.com/{self.repo}/releases/download/bazel-t0-{self.revision}/"
        files = {importer.ARTIFACT + ".zip": self.zip} if parts is None else dict(parts)
        files["producer.json"] = json.dumps(self.receipt).encode()
        reply[f"https://api.github.com/repos/{self.repo}/commits/{self.revision}"] = self.merge
        def asset(url):
            self.assertTrue(url.startswith(release))
            name = url.removeprefix(release)
            if name == missing_asset or name not in files:
                raise HTTPError(url, 404, "not published", {}, None)
            return io.BytesIO(files[name])
        def github(url, host, *, timeout, headers):
            self.assertEqual(host, "api.github.com")
            self.assertNotIn("Authorization", headers)
            return io.BytesIO(json.dumps(reply[url]).encode())
        with patch.object(importer, "open_release_asset", asset), patch.object(importer, "open_https", github):
            with redirect_stdout(io.StringIO()):
                importer.import_disk(self.repo, self.revision, self.target, run_id=13, wait_minutes=wait_minutes,
                                     pull_request=pull_request)

    def test_republish_checked_out_commit_and_disk_in_azure_layout(self):
        """The dispatch and the disk must both match Azure’s checked-out PR merge."""
        self.run_import()
        self.assertEqual((self.target / importer.DISK).read_bytes(), self.disk)
        source = json.loads((self.target / "vs-disk-source.json").read_text())
        self.assertEqual((source["revision"], source["disk_sha256"], source["artifact_id"]),
                         (self.revision, hashlib.sha256(self.disk).hexdigest(), 47))
        self.assertFalse((self.target.parent / "unrelated").exists())

    def test_multipart_mirror_must_reproduce_the_original_actions_zip(self):
        """Each part must have its expected length and the joined ZIP must match GitHub's digest."""
        parts = {f"{importer.ARTIFACT}.zip.part-{index:04d}": self.zip[start:start + 64]
                 for index, start in enumerate(range(0, len(self.zip), 64))}
        first = f"{importer.ARTIFACT}.zip.part-0000"
        with patch.object(importer, "RELEASE_ASSET_LIMIT", len(self.zip)), \
                patch.object(importer, "RELEASE_PART_BYTES", 64):
            with self.assertRaises(HTTPError):
                self.run_import(parts=parts, missing_asset=first)
            for invalid, error in ((parts[first][:-1], "Incomplete download"),
                                   (parts[first] + b"x", "exceeds the expected size"),
                                   (b"x" * 64, "artifact SHA-256")):
                with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                    self.run_import(parts={**parts, first: invalid})
            self.assertFalse(self.target.exists())
            self.run_import(parts=parts)
        source = json.loads((self.target / "vs-disk-source.json").read_text())
        self.assertEqual(source["artifact_sha256"], hashlib.sha256(self.zip).hexdigest())
        self.assertEqual((self.target / importer.DISK).read_bytes(), self.disk)

    def test_rejects_wrong_run_attempt_artifact_or_repository(self):
        for key, value in (("run_id", 300), ("run_attempt", 1), ("artifact_id", 99),
                           ("repository", "wrong/sonic-buildimage"), ("revision", "c" * 40)):
            with self.subTest(key=key), patch.dict(self.receipt, {key: value}):
                with self.assertRaises(ValueError):
                    self.run_import()
        self.assertFalse(self.target.exists())

    def test_worker_rejects_incomplete_or_failed_producer_without_waiting(self):
        for status, result in (("queued", None), ("in_progress", None), ("completed", "failure")):
            with self.subTest(status=status), patch.dict(self.run, status=status, conclusion=result):
                with patch.object(importer.time, "sleep", side_effect=AssertionError("must not wait")), \
                     self.assertRaisesRegex(ValueError, "has not passed"):
                    self.run_import()
        self.assertFalse(self.target.exists())

    def test_waits_for_this_revision_and_for_the_receipted_run_to_finish(self):
        """Azure may start before dispatch and see the release while the publisher is still running."""
        missing = HTTPError("release", 404, "not yet published", {}, None)
        running = dict(self.run, status="in_progress", conclusion=None)
        api = Mock(side_effect=[{"workflow_runs": []}, {"workflow_runs": [running]}, running, self.run])
        with patch.object(importer, "producer_receipt", side_effect=[missing, missing, self.receipt]), \
                patch.object(importer.time, "sleep") as sleep, redirect_stdout(io.StringIO()):
            result = importer.published_run(self.repo, self.revision, "release", None, api, float("inf"))
        self.assertEqual(result, (self.receipt, self.run))
        lookup = (f"actions/workflows/bazel-oci.yml/runs?event=workflow_dispatch&head_sha={self.revision}"
                  f"&branch=bazel-t0-{self.revision}&per_page=1")
        self.assertEqual(api.call_args_list, [call(lookup), call(lookup), call("actions/runs/13"), call("actions/runs/13")])
        self.assertEqual(sleep.call_count, 3)

    def test_missing_release_distinguishes_a_failed_finished_and_absent_producer(self):
        """A failed run is terminal; a successful run allows one release propagation interval."""
        missing = HTTPError("release", 404, "not yet published", {}, None)
        with patch.object(importer, "producer_receipt", side_effect=missing), patch.object(importer.time, "sleep") as sleep, \
                redirect_stdout(io.StringIO()):
            for result in ("failure", "cancelled", "timed_out"):
                with self.subTest(result=result), self.assertRaisesRegex(ValueError, result):
                    importer.published_run(self.repo, self.revision, "release", 13,
                                           Mock(return_value=dict(self.run, conclusion=result)), float("inf"))
            sleep.assert_not_called()
            with self.assertRaisesRegex(ValueError, "no release receipt"):
                importer.published_run(self.repo, self.revision, "release", 13, Mock(return_value=self.run), float("inf"))
            sleep.assert_called_once()
            sleep.reset_mock()
            with patch.object(importer.time, "monotonic", side_effect=[50, 60]), self.assertRaises(TimeoutError):
                importer.published_run(self.repo, self.revision, "release", None, Mock(return_value={"workflow_runs": []}), 60)
            sleep.assert_called_once_with(10)

    def test_waiting_still_rejects_an_invalid_published_disk_immediately(self):
        with patch.object(importer.time, "sleep", side_effect=AssertionError("must not wait")):
            with patch.dict(self.receipt, revision="c" * 40), self.assertRaisesRegex(ValueError, "different repository or source"):
                self.run_import(wait_minutes=10)
            with patch.dict(self.run, head_branch="master"), self.assertRaisesRegex(ValueError, "producer ref"):
                self.run_import(wait_minutes=10)
            self.make_zip(disk_sha="b" * 64)
            with self.assertRaisesRegex(ValueError, "Disk SHA-256"):
                self.run_import(wait_minutes=10)
        self.assertFalse(self.target.exists())

    def test_pr_publication_binds_the_actions_head_to_the_azure_merge(self):
        head, base = "b" * 40, "c" * 40
        pr = {"number": 42, "head": {"ref": "test-branch", "sha": head, "repo": {"id": 5}},
              "base": {"sha": base, "repo": {"id": 5}}}
        self.receipt.update(pull_request=42, base_sha=base, head_sha=head)
        self.run.update(event="pull_request", head_branch="test-branch", head_sha=head, pull_requests=[pr],
                        display_title=importer.PR_RUN_TITLE.format(42, self.revision))
        self.artifact["workflow_run"]["head_sha"] = head
        self.merge = {"sha": self.revision, "parents": [{"sha": base}, {"sha": head}]}
        with self.assertRaisesRegex(ValueError, "PR disk publisher"):
            self.run_import(pull_request=42)
        self.jobs.append({"name": "Publish the verified T0 disk for Azure", "conclusion": "success"})
        with self.assertRaisesRegex(ValueError, "producer pull request"):
            self.run_import(pull_request=43)
        with patch.dict(self.run["head_repository"], id=77), self.assertRaisesRegex(ValueError, "same-repository"):
            self.run_import(pull_request=42)
        with patch.dict(pr["head"]["repo"], id=99), self.assertRaisesRegex(ValueError, "same-repository pull request"):
            self.run_import(pull_request=42)
        with patch.dict(self.artifact["workflow_run"], head_sha=self.revision), self.assertRaisesRegex(ValueError, "selected run"):
            self.run_import(pull_request=42)
        for parents in ([{"sha": head}], [{"sha": "d" * 40}, {"sha": head}], [{"sha": head}, {"sha": base}]):
            with self.subTest(parents=parents), patch.dict(self.merge, parents=parents), self.assertRaisesRegex(ValueError, "parents"):
                self.run_import(pull_request=42)
        with patch.dict(self.run, event="workflow_dispatch"), self.assertRaisesRegex(ValueError, "same-repository"):
            self.run_import(pull_request=42)
        with self.assertRaisesRegex(ValueError, "tagged build receipt"):
            self.run_import()
        self.run_import(pull_request=42)
        self.assertEqual((self.target / importer.DISK).read_bytes(), self.disk)

    def test_pr_wait_ignores_unrelated_runs_and_reports_a_matching_failure_before_publication(self):
        base, head = "b" * 40, "c" * 40
        merge = {"sha": self.revision, "parents": [{"sha": base}, {"sha": head}]}
        pr = {"number": 42, "base": {"sha": base, "repo": {"id": 5}},
              "head": {"sha": head, "ref": "pilot", "repo": {"id": 5}}}
        failed = dict(self.run, event="pull_request", head_sha=head, head_branch="pilot", pull_requests=[pr],
                      display_title=importer.PR_RUN_TITLE.format(42, self.revision), conclusion="failure")
        irrelevant = [
            dict(failed, display_title=importer.PR_RUN_TITLE.format(42, "e" * 40)),
            dict(failed, pull_requests=[dict(pr, number=51)]),
            dict(failed, head_repository=None),
            dict(failed, pull_requests=[dict(pr, base={"sha": "d" * 40, "repo": {"id": 5}})]),
        ]
        api = Mock(side_effect=[merge, {"workflow_runs": irrelevant}, {"workflow_runs": [*irrelevant, failed]}])
        with patch.object(importer, "producer_receipt", side_effect=HTTPError("receipt", 404, "pending", {}, None)), \
                patch.object(importer.time, "sleep") as sleep, redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(ValueError, "Producer run 13 has not passed .failure"):
            importer.published_run(self.repo, self.revision, "release", None, api, float("inf"), expected_pr=42)
        sleep.assert_called_once_with(120)
        lookup = f"actions/workflows/bazel-oci.yml/runs?event=pull_request&head_sha={head}&per_page=100"
        self.assertEqual(api.call_args_list, [call(f"commits/{self.revision}"), call(lookup), call(lookup)])

        # Other CI can keep the run active even though this attempt can no longer publish its disk.
        running = dict(failed, status="in_progress", conclusion=None)
        jobs = [{"name": importer.JOB, "status": "completed", "conclusion": "failure"}]
        api = Mock(side_effect=[merge, {"workflow_runs": [running]}, {"jobs": jobs, "total_count": 1}])
        with patch.object(importer, "producer_receipt", side_effect=HTTPError("receipt", 404, "pending", {}, None)), \
                patch.object(importer.time, "sleep", side_effect=AssertionError("failed disk cannot be published")), \
                self.assertRaisesRegex(ValueError, "finished with failure"):
            importer.published_run(self.repo, self.revision, "release", None, api, float("inf"), expected_pr=42)

    def test_rejects_pr_head_dispatch_for_azure_merge(self):
        # A correct-looking revision.txt alone cannot authorize a different workflow commit.
        with patch.dict(self.run, head_sha="c" * 40), self.assertRaisesRegex(ValueError, "Producer commit"):
            self.run_import()
        self.assertFalse(self.target.exists())

    def test_rejects_artifacts_outside_the_current_attempts_upload(self):
        """A disk from an earlier attempt shares the run ID, SHA and artifact name."""
        for created_at in ("2026-12-02T06:00:00Z", "2026-12-02T08:44:13Z"):
            with self.subTest(created_at=created_at), patch.dict(self.artifact, created_at=created_at):
                with self.assertRaisesRegex(ValueError, "this attempt's upload step"):
                    self.run_import()
        self.assertFalse(self.target.exists())

    def test_rejects_skipped_boot_and_the_standalone_installer_workflow(self):
        with patch.dict(self.run, path=".github/workflows/bazel-image-rules.yml"), self.assertRaises(ValueError):
            self.run_import()
        step = next(step for step in self.job["steps"] if step["name"] == "Install and boot the T0 disk")
        with patch.dict(step, conclusion="skipped"), self.assertRaisesRegex(ValueError, "producer steps"):
            self.run_import()
        self.assertFalse(self.target.exists())

    def test_bad_zip_disk_or_embedded_revision_never_publishes(self):
        with patch.dict(self.artifact, digest="sha256:" + "0" * 64), self.assertRaisesRegex(ValueError, "artifact SHA-256"):
            self.run_import()
        self.make_zip(disk_sha="0" * 64)
        with self.assertRaisesRegex(ValueError, "Disk SHA-256"):
            self.run_import()
        self.make_zip(revision="b" * 40)
        with self.assertRaisesRegex(ValueError, "source revision"):
            self.run_import()
        self.assertFalse(self.target.exists())

    def test_missing_receipt_archive_or_actions_artifact_fails_without_waiting(self):
        with patch.object(importer.time, "sleep", side_effect=AssertionError("must not wait")):
            for name in ("producer.json", importer.ARTIFACT + ".zip"):
                with self.subTest(name=name), self.assertRaises(HTTPError) as error:
                    self.run_import(missing_asset=name)
                self.assertEqual(error.exception.code, 404)
            with self.assertRaisesRegex(ValueError, "Expected one available T0 disk artifact"):
                self.run_import(artifacts=[])
        self.assertFalse(self.target.exists())

    def test_long_rate_limit_does_not_hold_an_azure_worker(self):
        exhausted = HTTPError("https://api.github.com", 403, "rate limit",
                              {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "86500"}, None)
        with patch.object(importer, "open_https", side_effect=exhausted), \
             patch.object(importer.time, "time", return_value=100), \
             patch.object(importer.time, "monotonic", return_value=0), \
             patch.object(importer.time, "sleep", side_effect=AssertionError("must not wait")):
            with self.assertRaises(HTTPError):
                importer.github_json("https://api.github.com", 60)

    def test_public_api_waits_for_rate_limit_reset(self):
        exhausted = HTTPError("https://api.github.com", 403, "rate limit",
                              {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "100"}, None)
        with patch.object(importer, "open_https", side_effect=[exhausted, io.BytesIO(b'{"ok": true}')]), \
             patch.object(importer.time, "time", return_value=95), patch.object(importer.time, "sleep") as sleep, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(importer.github_json("https://api.github.com", float("inf")), {"ok": True})
            sleep.assert_called_once_with(6)

    def test_release_redirect_uses_only_github_storage(self):
        unexpected = HTTPError("https://github.com", 302, "redirect", {"Location": "https://other.invalid/a"}, None)
        with patch.object(importer, "open_https", side_effect=unexpected) as download:
            with self.assertRaisesRegex(ValueError, "asset origin"):
                importer.open_release_asset("https://github.com/example/sonic-buildimage/releases/download/tag/a")
            self.assertEqual(download.call_count, 1)


class ImportImageGroupTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.repository = "example/sonic-buildimage"
        self.revision = "a" * 40
        self.run = {"id": 13, "run_attempt": 2, "repository": {"id": 5, "full_name": self.repository},
                    "head_repository": {"id": 5}, "status": "completed", "conclusion": "success",
                    "path": importer.WORKFLOW, "event": "workflow_dispatch", "head_sha": self.revision,
                    "head_branch": "bazel-t0-" + self.revision}
        self.receipt = {"schema": 2, "repository": self.repository, "revision": self.revision,
                        "run_id": 13, "run_attempt": 2, "artifacts": {}}
        self.tag = {"ref": "refs/tags/bazel-t0-" + self.revision, "object": {"type": "commit", "sha": self.revision}}
        self.jobs = [{"id": 31, "run_attempt": 2, "name": importer.SUITE_PUBLISH_JOB, "conclusion": "success"}]
        self.metadata = {}
        self.files = {}
        for group, products in importer.PRODUCTS.items():
            steps = {}
            for product in products:
                name = product.filename
                artifact_id = 47 + len(self.files)
                data = gzip.compress(("payload for " + name).encode(), mtime=0)
                self.files[name] = data
                self.receipt["artifacts"][name] = artifact_id
                self.metadata[artifact_id] = {
                    "id": artifact_id, "name": name, "expired": False, "size_in_bytes": len(data),
                    "digest": "sha256:" + hashlib.sha256(data).hexdigest(), "created_at": "2026-12-02T08:44:00Z",
                    "workflow_run": {"id": 13, "repository_id": 5, "head_sha": self.revision},
                }
                for step in (*product.build_steps, product.upload_step):
                    steps[step] = {"name": step, "conclusion": "success", "started_at": "2026-12-02T08:43:00Z",
                                   "completed_at": "2026-12-02T08:45:00Z"}
            self.jobs.append({"id": 32 + len(self.jobs), "run_attempt": 2, "name": products[0].job, "conclusion": "success",
                              "steps": list(steps.values())})

    def import_group(self, group, *, pull_request=None):
        api_root = f"https://api.github.com/repos/{self.repository}/"
        tag = f"bazel-t0-{self.revision}"
        if pull_request is not None:
            tag = f"bazel-t0-pr-{pull_request}-{self.revision}"
        release_root = f"https://github.com/{self.repository}/releases/download/{tag}/"
        def github(url, deadline):
            self.assertTrue(url.startswith(api_root))
            path = url.removeprefix(api_root)
            if path == f"commits/{self.revision}":
                return {"sha": self.revision, "parents": [{"sha": self.receipt[k]} for k in ("base_sha", "head_sha")]}
            if path == "actions/runs/13":
                return self.run
            if path == f"git/ref/tags/bazel-t0-{self.revision}":
                return self.tag
            if path == "actions/runs/13/jobs?filter=all&per_page=100":
                return {"jobs": self.jobs, "total_count": len(self.jobs)}
            self.assertTrue(path.startswith("actions/artifacts/"), path)
            return self.metadata[int(path.removeprefix("actions/artifacts/"))]

        def asset(url):
            self.assertTrue(url.startswith(release_root))
            name = url.removeprefix(release_root)
            if name == "producer.json":
                return io.BytesIO(json.dumps(self.receipt).encode())
            return io.BytesIO(self.files[name])

        with patch.object(importer, "github_json", github), patch.object(importer, "open_release_asset", asset), \
                redirect_stdout(io.StringIO()):
            importer.import_disk(self.repository, self.revision, self.work / group / "target", group=group,
                                 pull_request=pull_request)

    def test_upstream_tag_push_can_supply_both_groups(self):
        """Azure accepts a push only from the upstream workflow on the matching merge tag."""
        self.run.update(event="push", display_title=importer.TAG_RUN_TITLE.format(self.revision))
        with self.assertRaisesRegex(ValueError, "repository or workflow"):
            self.import_group("vs")
        self.repository = self.receipt["repository"] = self.run["repository"]["full_name"] = "sonic-net/sonic-buildimage"
        for changes in ({"head_branch": "master"}, {"event": "pull_request_target"},
                        {"head_sha": "b" * 40}, {"display_title": "push to master"}):
            with self.subTest(changes=changes), patch.dict(self.run, changes), self.assertRaises(ValueError):
                self.import_group("vs")
        with patch.dict(self.tag["object"], sha="b" * 40), self.assertRaisesRegex(ValueError, "approval tag"):
            self.import_group("vs")
        for group in ("vs", "vpp"):
            self.import_group(group)
            for product in importer.PRODUCTS[group]:
                self.assertEqual((self.work / group / "target" / product.filename).read_bytes(),
                                 self.files[product.filename])

    def test_same_merge_has_separate_dispatch_and_fork_pr_releases(self):
        """A fork PR must download from its own release even if the upstream test merge has the same SHA."""
        self.import_group("vs")
        base, head = "b" * 40, "c" * 40
        self.receipt.update(pull_request=42, base_sha=base, head_sha=head)
        pr = {"number": 42, "base": {"sha": base, "repo": {"id": 5}},
              "head": {"sha": head, "ref": "pilot", "repo": {"id": 5}}}
        self.run.update(event="pull_request", head_sha=head, head_branch="pilot", pull_requests=[pr],
                        display_title=importer.PR_RUN_TITLE.format(42, self.revision))
        for artifact in self.metadata.values():
            artifact["workflow_run"]["head_sha"] = head
        self.import_group("vpp", pull_request=42)

    def test_each_worker_publishes_only_its_complete_verified_group(self):
        """The VS and VPP workers must retain the original raw uploads and a matching per-file receipt."""
        for group, products in importer.PRODUCTS.items():
            with self.subTest(group=group):
                self.import_group(group)
                output = self.work / group / "target"
                names = {p.filename for p in products}
                self.assertEqual({p.name for p in output.iterdir()}, names | {"vs-disk-source.json"})
                evidence = json.loads((output / "vs-disk-source.json").read_text())
                self.assertEqual((evidence["revision"], evidence["run_id"], evidence["run_attempt"]),
                                 (self.revision, 13, 2))
                self.assertEqual(set(evidence["artifacts"]), names)
                for name in names:
                    self.assertEqual((output / name).read_bytes(), self.files[name])
                    record = evidence["artifacts"][name]
                    self.assertEqual(record["artifact_id"], self.receipt["artifacts"][name])
                    self.assertEqual(record["sha256"], hashlib.sha256(self.files[name]).hexdigest())

    def test_wait_stage_checks_the_revision_and_schema_without_downloading_disks(self):
        """The small wait agent only needs the producer's receipt and GitHub status."""
        with patch.object(importer, "github_json", return_value=self.run) as api, \
                patch.object(importer, "producer_receipt", return_value=self.receipt), \
                patch.object(importer, "download_asset") as download, redirect_stdout(io.StringIO()):
            importer.import_disk(self.repository, self.revision, None)
            self.assertIn(f"/repos/{self.repository}/actions/runs/13", api.call_args.args[0])
            with patch.dict(self.receipt, schema=1), self.assertRaisesRegex(ValueError, "full VS"):
                importer.import_disk(self.repository, self.revision, None)
            download.assert_not_called()

    def test_tagged_wait_reports_the_failed_vpp_build_without_waiting_for_vs(self):
        """A cold VS build can remain active long after its companion VPP producer failed."""
        running = dict(self.run, status="in_progress", conclusion=None)
        jobs = {"jobs": [dict(name=importer.VPP_JOB, status="completed", conclusion="failure")], "total_count": 1}
        missing = HTTPError("release", 404, "not published yet", {}, None)
        with patch.object(importer, "producer_receipt", side_effect=missing), \
                patch.object(importer.time, "sleep", side_effect=AssertionError("must not wait")), \
                self.assertRaisesRegex(ValueError, "VPP installer.*failure"):
            importer.published_run(self.repository, self.revision, "release", 13,
                                   Mock(side_effect=[running, jobs]), float("inf"), full_suite=True)

    def test_raw_image_can_span_assets_and_detect_corruption(self):
        """The large single disk is written once from ordered pieces and verified over the complete bytes."""
        name = "sonic-vpp.img.gz"
        original = self.files.pop(name)
        block = 13
        for index, offset in enumerate(range(0, len(original), block)):
            self.files[f"{name}.part-{index:04d}"] = original[offset:offset + block]
        with patch.object(importer, "RELEASE_ASSET_LIMIT", len(original)), patch.object(importer, "RELEASE_PART_BYTES", block):
            with patch.dict(self.files, {name + ".part-0001": b"x" * block}), self.assertRaisesRegex(ValueError, "SHA-256"):
                self.import_group("vpp")
            self.assertFalse((self.work / "vpp" / "target").exists())
            self.import_group("vpp")
        self.assertEqual((self.work / "vpp" / "target" / name).read_bytes(), original)

    def test_partial_or_ambiguous_receipt_does_not_publish_any_group(self):
        """Even a VPP worker must reject a release receipt that omits or aliases a VS product."""
        ids = dict(self.receipt["artifacts"])
        for invalid in ({k: v for k, v in ids.items() if k != "sonic-6asic-vs.img.gz"},
                        {**ids, "docker-ptf.gz": ids["docker-sonic-vs.gz"]}):
            with self.subTest(ids=invalid), patch.dict(self.receipt, artifacts=invalid), \
                    self.assertRaisesRegex(ValueError, "Incomplete or duplicate"):
                self.import_group("vpp")
        self.assertFalse((self.work / "vpp" / "target").exists())

    def test_retry_reuses_an_earlier_success_only_if_its_job_was_not_rerun(self):
        """Retrying VPP should retain a valid VS upload. Retrying VS must replace the old upload."""
        vs_job = next(job for job in self.jobs if job["name"] == importer.JOB)
        vs_job["run_attempt"] = 1
        self.import_group("vs")
        self.jobs.append(dict(vs_job, id=90, run_attempt=2, conclusion="failure"))
        with self.assertRaisesRegex(ValueError, "Missing successful job in attempt 2"):
            self.import_group("vs")

    def test_failed_skipped_stale_or_wrong_upload_never_leaks_a_partial_group(self):
        """Reject a sibling returned by a different run or outside the successful producer's upload window."""
        product = importer.PRODUCTS["vs"][-1]
        metadata = self.metadata[self.receipt["artifacts"][product.filename]]
        job = next(j for j in self.jobs if j["name"] == product.job)
        upload = next(s for s in job["steps"] if s["name"] == product.upload_step)
        cases = [(self.jobs[0], {"conclusion": "skipped"}), (upload, {"conclusion": "skipped"}),
                 (metadata, {"created_at": "2026-12-01T00:00:00Z"}), (metadata, {"digest": "sha256:" + "0" * 64}),
                 (metadata["workflow_run"], {"id": 14}), (metadata["workflow_run"], {"repository_id": 6}),
                 (metadata["workflow_run"], {"head_sha": "b" * 40})]
        for item, changes in cases:
            with self.subTest(changes=changes), patch.dict(item, changes), self.assertRaises(ValueError):
                self.import_group("vs")
            self.assertFalse((self.work / "vs" / "target").exists())


if __name__ == "__main__":
    unittest.main()
