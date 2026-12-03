"""Verify that Azure publishes exactly the successful GitHub T0 disk it requested."""

from contextlib import redirect_stdout
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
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
                    "run_attempt": 2, "head_sha": self.revision}
        self.job = {"name": importer.JOB, "id": 31, "conclusion": "success",
                    "steps": [{"name": name, "conclusion": "success"} for name in importer.STEPS]}
        self.upload = next(step for step in self.job["steps"] if step["name"] == importer.UPLOAD_STEP)
        self.upload.update(started_at="2026-12-02T08:43:43Z", completed_at="2026-12-02T08:44:12Z")
        self.artifact = {"id": 47, "name": importer.ARTIFACT, "expired": False,
                         "created_at": "2026-12-02T08:44:12Z",
                         "workflow_run": {"id": 13, "head_sha": self.revision, "repository_id": 5}}
        self.make_zip()

    def make_zip(self, revision=None, disk_sha=None):
        stream = io.BytesIO()
        with ZipFile(stream, "w") as bundle:
            prefix = importer.PREFIX
            bundle.writestr(prefix + importer.DISK, self.disk)
            bundle.writestr(prefix + "revision.txt", (revision or self.revision) + "\n")
            sha = disk_sha or hashlib.sha256(self.disk).hexdigest()
            bundle.writestr(prefix + "SHA256SUMS", f"{sha}  sonic-vs.img.gz\n")
            bundle.writestr("../unrelated", "never extracted")
        self.zip = stream.getvalue()
        self.artifact.update(digest="sha256:" + hashlib.sha256(self.zip).hexdigest(), size_in_bytes=len(self.zip))

    def run_import(self, *, missing_asset=None, artifacts=None):
        prefix = f"https://api.github.com/repos/{self.repo}/actions/runs/13"
        reply = {prefix: self.run, prefix + "/attempts/2/jobs?per_page=100": {"jobs": [self.job]},
                 prefix + "/artifacts?name=sonic-vs-t0-amd64&per_page=100": {
                     "artifacts": [self.artifact] if artifacts is None else artifacts}}
        release = f"https://github.com/{self.repo}/releases/download/bazel-t0-{self.revision}/"
        def asset(url):
            if missing_asset and url == release + missing_asset:
                raise HTTPError(url, 404, "not published", {}, None)
            return io.BytesIO({release + "producer.json": json.dumps(self.receipt).encode(),
                               release + "sonic-vs-t0-amd64.zip": self.zip}[url])
        def github(url, host, *, timeout, headers):
            self.assertEqual(host, "api.github.com")
            self.assertNotIn("Authorization", headers)
            return io.BytesIO(json.dumps(reply[url]).encode())
        with patch.object(importer, "open_release_asset", asset), patch.object(importer, "open_https", github):
            with redirect_stdout(io.StringIO()):
                importer.import_disk(self.repo, self.revision, self.target, run_id=13)

    def test_republish_checked_out_commit_and_disk_in_azure_layout(self):
        """The dispatch and the disk must both match Azure’s checked-out PR merge."""
        self.run_import()
        self.assertEqual((self.target / importer.DISK).read_bytes(), self.disk)
        source = json.loads((self.target / "vs-disk-source.json").read_text())
        self.assertEqual((source["revision"], source["disk_sha256"], source["artifact_id"]),
                         (self.revision, hashlib.sha256(self.disk).hexdigest(), 47))
        self.assertFalse((self.target.parent / "unrelated").exists())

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

    def test_rejects_pr_head_dispatch_for_azure_merge(self):
        # A correct-looking revision.txt alone cannot authorize a different workflow commit.
        with patch.dict(self.run, head_sha="c" * 40), self.assertRaisesRegex(ValueError, "dispatch commit"):
            self.run_import()
        self.assertFalse(self.target.exists())

    def test_rejects_artifacts_outside_the_current_attempts_upload(self):
        """A disk from an earlier attempt shares the run ID, SHA and artifact name."""
        for created_at in ("2026-12-02T06:00:00Z", "2026-12-02T08:44:13Z"):
            with self.subTest(created_at=created_at), patch.dict(self.artifact, created_at=created_at):
                with self.assertRaisesRegex(ValueError, "this attempt's upload step"):
                    self.run_import()
        self.assertFalse(self.target.exists())

    def test_rejects_skipped_boot_and_wrong_workflow(self):
        with patch.dict(self.run, path=".github/workflows/other.yml"), self.assertRaises(ValueError):
            self.run_import()
        step = next(step for step in self.job["steps"] if step["name"] == "Install and boot the T0 disk")
        with patch.dict(step, conclusion="skipped"), self.assertRaisesRegex(ValueError, "producer steps"):
            self.run_import()
        self.assertFalse(self.target.exists())

    def test_bad_zip_disk_or_embedded_revision_never_publishes(self):
        with patch.dict(self.artifact, digest="sha256:" + "0" * 64), self.assertRaisesRegex(ValueError, "ZIP"):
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


if __name__ == "__main__":
    unittest.main()
