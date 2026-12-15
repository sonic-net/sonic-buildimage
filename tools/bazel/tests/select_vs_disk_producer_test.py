"""Exercise Azure's routing decision against the PR, merge and upstream tag that authorize it."""

import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
import select_vs_disk_producer as selector


BASE, HEAD, MERGE = "a" * 40, "b" * 40, "c" * 40
PR = selector.UPSTREAM + "/pulls/123"
REF = selector.UPSTREAM + "/git/ref/pull/123/merge"
COMMIT = selector.UPSTREAM + "/git/commits/" + MERGE
TAG = selector.UPSTREAM + "/git/ref/tags/bazel-t0-" + MERGE


class SelectVsDiskProducerTest(unittest.TestCase):
    def setUp(self):
        self.responses = {
            PR: {"number": 123, "state": "open", "body": selector.WAIT_MARKER,
                 "base": {"repo": {"id": 53432472, "full_name": selector.UPSTREAM}, "ref": "master"},
                 "head": {"repo": {"id": 1159180294, "full_name": "example/sonic-buildimage", "fork": True}, "sha": HEAD}},
            REF: {"ref": "refs/pull/123/merge", "object": {"type": "commit", "sha": MERGE}},
            COMMIT: {"sha": MERGE, "parents": [{"sha": BASE}, {"sha": HEAD}]},
            TAG: {"ref": "refs/tags/bazel-t0-" + MERGE, "object": {"type": "commit", "sha": MERGE}},
        }
        self.reads = []
        self.now = 0

    def read(self, path, deadline):
        self.reads.append(path)
        return self.responses[path]

    def sleep(self, duration):
        self.now += duration

    def select(self, seconds=0, read=None):
        with patch.object(selector, "read_github", side_effect=read or self.read), \
                patch.object(selector.time, "monotonic", side_effect=lambda: self.now), \
                patch.object(selector.time, "sleep", side_effect=self.sleep):
            return selector.select_producer(123, MERGE, seconds)

    def test_only_the_upstream_tag_for_the_exact_upstream_merge_selects_the_producer(self):
        self.assertEqual(self.select(), selector.UPSTREAM)
        self.assertEqual(self.reads, [PR, TAG, COMMIT, PR, REF])

    def test_ineligible_pr_never_polls_the_tag(self):
        for target, key, value in (
                (self.responses[PR], "number", 124), (self.responses[PR], "state", "closed"),
                (self.responses[PR]["base"], "ref", "release"),
                (self.responses[PR]["base"]["repo"], "id", 7),
                (self.responses[PR]["head"]["repo"], "id", 53432472),
                (self.responses[PR]["head"]["repo"], "fork", False),
                (self.responses[PR]["head"], "repo", None), (self.responses[PR]["head"], "sha", "abc")):
            with self.subTest(key=key, value=value), patch.dict(target, {key: value}):
                self.reads.clear()
                self.assertEqual(self.select(seconds=30), "none")
                self.assertEqual(self.reads, [PR])

    def test_absent_or_malformed_git_objects_and_wrong_merge_parents_never_select(self):
        for endpoint in (REF, TAG):
            for response in (None, {}, {"ref": self.responses[endpoint]["ref"], "object": "bad"},
                             dict(self.responses[endpoint], ref="refs/heads/other"),
                             dict(self.responses[endpoint], object={"type": "tag", "sha": MERGE}),
                             dict(self.responses[endpoint], object={"type": "commit", "sha": HEAD})):
                with self.subTest(endpoint=endpoint, response=response), patch.dict(self.responses, {endpoint: response}):
                    self.assertEqual(self.select(seconds=30), "none")
                    self.assertEqual(self.now, 0)
        for endpoint in (PR, REF, COMMIT, TAG):
            with self.subTest(missing=endpoint), patch.dict(self.responses, {endpoint: selector.MISSING}):
                self.assertEqual(self.select(), "none")
        for response in ({"sha": HEAD, "parents": [{"sha": BASE}, {"sha": HEAD}]}, {"sha": MERGE},
                         {"sha": MERGE, "parents": [None, {"sha": HEAD}]},
                         {"sha": MERGE, "parents": [{"sha": HEAD}, {"sha": BASE}]}):
            with self.subTest(commit=response), patch.dict(self.responses, {COMMIT: response}):
                self.assertEqual(self.select(), "none")

    def test_unmarked_pr_does_not_wait_and_a_fork_tag_has_no_authority(self):
        with patch.dict(self.responses[PR], body=None), patch.dict(self.responses, {
                TAG: selector.MISSING, TAG.replace("sonic-net/", "example/"): self.responses[TAG]}):
            self.assertEqual(self.select(180), "none")
            self.assertEqual(self.now, 0)
            self.assertEqual(self.reads, [PR, TAG])

    def test_tag_can_appear_during_the_short_wait_and_a_missing_tag_falls_back(self):
        def publish_after_poll(path, deadline):
            return selector.MISSING if path == TAG and self.now == 0 else self.read(path, deadline)

        self.assertEqual(self.select(25, publish_after_poll), selector.UPSTREAM)
        self.assertEqual(self.now, 10)
        with patch.dict(self.responses, {TAG: selector.MISSING}):
            self.assertEqual(self.select(11), "none")
            self.assertEqual(self.now, 21)

    def test_rechecks_the_live_pr_and_merge_ref_before_selecting(self):
        for path, replacement in ((PR, dict(self.responses[PR], state="closed")),
                                  (REF, dict(self.responses[REF], object={"type": "commit", "sha": HEAD}))):
            def update_pr(request, deadline):
                if TAG in self.reads and request == path:
                    return replacement
                return self.read(request, deadline)

            with self.subTest(path=path):
                self.reads.clear()
                self.assertEqual(self.select(read=update_pr), "none")

    def test_missing_ref_and_github_api_error_have_distinct_outcomes(self):
        for status in (404, 403, 500):
            error = HTTPError("https://api.github.com", status, "error", {}, io.BytesIO())
            with self.subTest(status=status), patch.object(selector, "github_json", side_effect=error):
                if status == 404:
                    self.assertIs(selector.read_github(TAG, 10), selector.MISSING)
                else:
                    with self.assertRaises(HTTPError):
                        selector.read_github(TAG, 10)

    def test_rejects_invalid_input_before_contacting_github(self):
        for args in ((0, MERGE, 0), (123, "HEAD", 0), (123, MERGE, -1),
                     (123, MERGE, selector.MAX_WAIT_SECONDS + 1)):
            with self.subTest(args=args), patch.object(selector, "read_github") as reader:
                with self.assertRaises(ValueError):
                    selector.select_producer(*args)
                reader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
