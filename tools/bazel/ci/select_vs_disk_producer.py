"""Use upstream test images only for a maintainer-tagged Azure PR merge."""

import argparse
from contextlib import redirect_stdout
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from import_vs_disk import github_json


UPSTREAM = "sonic-net/sonic-buildimage"
WAIT_MARKER = "<!-- bazel-vs-images -->"
MAX_WAIT_SECONDS = 180
SHA = re.compile(r"[0-9a-f]{40}")
MISSING = object()


def read_github(path, deadline):
    try:
        # Only the selected repository name belongs on the command's stdout.
        with redirect_stdout(sys.stderr):
            return github_json("https://api.github.com/repos/" + path, deadline)
    except HTTPError as error:
        if error.code != 404:
            raise
        error.close()
        return MISSING


def fork_head(pr, number):
    """Require an open fork PR targeting the upstream master branch."""
    if not isinstance(pr, dict) or pr.get("number") != number or pr.get("state") != "open":
        return None
    base, head = pr.get("base"), pr.get("head")
    if not isinstance(base, dict) or not isinstance(head, dict) or base.get("ref") != "master":
        return None
    repo = base.get("repo")
    if not isinstance(repo, dict) or repo.get("id") != 53432472 or repo.get("full_name") != UPSTREAM:
        return None
    source = head.get("repo")
    if not isinstance(source, dict) or not source.get("fork") or source.get("id") == repo["id"]:
        return None
    sha = head.get("sha")
    return sha if isinstance(sha, str) and SHA.fullmatch(sha) else None


def commit_ref(record, ref, revision):
    if not isinstance(record, dict) or record.get("ref") != "refs/" + ref:
        return False
    obj = record.get("object")
    return isinstance(obj, dict) and obj.get("type") == "commit" and obj.get("sha") == revision


def select_producer(number, revision, wait_seconds=0):
    if type(number) is not int or number < 1 or not isinstance(revision, str) or not SHA.fullmatch(revision):
        raise ValueError("Expected a positive PR number and a full Azure checkout SHA")
    if not 0 <= wait_seconds <= MAX_WAIT_SECONDS:
        raise ValueError(f"Tag wait must be between 0 and {MAX_WAIT_SECONDS} seconds")
    deadline = time.monotonic() + wait_seconds
    pr_path = f"{UPSTREAM}/pulls/{number}"
    merge_ref = f"pull/{number}/merge"
    merge_path = f"{UPSTREAM}/git/ref/{merge_ref}"
    pr = read_github(pr_path, deadline)
    head = fork_head(pr, number)
    if not head:
        return "none"

    # Only upstream maintainers can tag a reviewed merge. An author can ask
    # Azure to wait briefly for the tag, but cannot authorize a build.
    tag_ref = f"tags/bazel-t0-{revision}"
    tag_path = f"{UPSTREAM}/git/ref/{tag_ref}"
    tag = read_github(tag_path, deadline)
    while tag is MISSING and WAIT_MARKER in (pr.get("body") or ""):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "none"
        time.sleep(min(10, remaining))
        tag = read_github(tag_path, deadline)
    if not commit_ref(tag, tag_ref, revision):
        return "none"

    commit = read_github(f"{UPSTREAM}/git/commits/{revision}", deadline)
    if not isinstance(commit, dict) or commit.get("sha") != revision:
        return "none"
    parents = commit.get("parents")
    if not isinstance(parents, list) or len(parents) != 2 or not all(isinstance(p, dict) for p in parents):
        return "none"
    base = parents[0].get("sha")
    if not isinstance(base, str) or not SHA.fullmatch(base) or parents[1].get("sha") != head:
        return "none"

    if (fork_head(read_github(pr_path, deadline), number) != head or
            not commit_ref(read_github(merge_path, deadline), merge_ref, revision)):
        return "none"
    return UPSTREAM


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pull-request", type=int, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--wait-seconds", type=int, default=0)
    args = parser.parse_args()
    print(select_producer(args.pull_request, args.revision, args.wait_seconds))
