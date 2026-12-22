"""Verify GitHub Actions test images and stage them for the current Azure build."""

import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from https_download import open_https


ARTIFACT = "sonic-vs-t0-amd64"
DISK = "sonic-vs.img.gz"
RELEASE_ASSET_LIMIT = 2**31  # GitHub requires each release asset to be smaller than 2 GiB.
RELEASE_PART_BYTES = 2**30
WORKFLOW = ".github/workflows/bazel-oci.yml"
UPSTREAM = "sonic-net/sonic-buildimage"
PR_RUN_TITLE = "VS test images for PR {0} merge {1}"
TAG_RUN_TITLE = "VS and VPP test images for {0}"
LEGACY_RUN_TITLE = "VS T0 PR {0} merge {1}"
JOB = "[OPTIONAL] VS installer in SONiC slave (AMD64)"
PUBLISH_JOB = "Publish the verified T0 disk for Azure"
SUITE_PUBLISH_JOB = "Publish the verified VS test images for Azure"
VPP_JOB = "Build the VPP installer and boot its test disk (AMD64)"
UPLOAD_STEP = "Upload the boot-tested T0 disk"
STEPS = {
    "Build sonic-vs.bin through the host Make wrapper",
    "Install and boot the T0 disk",
    UPLOAD_STEP,
}


@dataclass(frozen=True)
class Product:
    filename: str
    job: str
    build_steps: tuple[str, ...]
    upload_step: str


VS_INSTALL = ("Build sonic-vs.bin through the host Make wrapper", "Install and boot the VS test disks")
VS_CONTAINERS = ("Build cSONiC and PTF test images",)
PRODUCTS = {
    "vs": (
        Product("sonic-vs.img.gz", JOB, VS_INSTALL, "Upload the boot-tested VS disk (1 ASIC)"),
        Product("sonic-4asic-vs.img.gz", JOB, VS_INSTALL, "Upload the boot-tested VS disk (4 ASICs)"),
        Product("sonic-6asic-vs.img.gz", JOB, VS_INSTALL, "Upload the boot-tested VS disk (6 ASICs)"),
        Product("docker-sonic-vs.gz", JOB, VS_CONTAINERS, "Upload the cSONiC test image"),
        Product("docker-ptf.gz", JOB, VS_CONTAINERS, "Upload the PTF test image"),
    ),
    "vpp": (
        Product("sonic-vpp.img.gz", VPP_JOB, ("Build the VPP test disk",), "Upload the VPP test disk"),
    ),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def copy_with_hash(source, destination, expected_size, digest):
    size = 0
    for chunk in iter(lambda: source.read(1024 * 1024), b""):
        size += len(chunk)
        require(size <= expected_size, "Download exceeds the expected size")
        digest.update(chunk)
        destination.write(chunk)
    require(size == expected_size, "Incomplete download")


def download_archive(release, artifact, archive):
    """Restore the Actions ZIP using the size GitHub reports for the original artifact."""
    return download_asset(release, ARTIFACT + ".zip", artifact, archive)


def download_asset(release, name, artifact, destination_path):
    """Stream one original upload (or its numbered parts) and verify GitHub's digest."""
    size = artifact["size_in_bytes"]
    require(type(size) is int and size > 0, "Invalid GitHub artifact size")
    url = f"{release}/{name}"
    part_size = size if size < RELEASE_ASSET_LIMIT else RELEASE_PART_BYTES
    digest = hashlib.sha256()
    with destination_path.open("xb") as destination:
        for index, offset in enumerate(range(0, size, part_size)):
            asset = url if size < RELEASE_ASSET_LIMIT else f"{url}.part-{index:04d}"
            with open_release_asset(asset) as source:
                copy_with_hash(source, destination, min(part_size, size - offset), digest)
    archive_sha = digest.hexdigest()
    require("sha256:" + archive_sha == artifact["digest"],
            f"Release asset {name} differs from GitHub's artifact SHA-256")
    return archive_sha


def commit_ref(record, ref, revision):
    """Require an exact Git ref pointing directly to the expected commit."""
    if not isinstance(record, dict) or record.get("ref") != "refs/" + ref:
        return False
    obj = record.get("object")
    return isinstance(obj, dict) and obj.get("type") == "commit" and obj.get("sha") == revision


def matches_pr_run(run, repository, number, revision, parents):
    """The title records the immutable merge; a workflow run's linked PR metadata can change later."""
    base, head = parents
    repo_id = run["repository"]["id"]
    return (run["event"] == "pull_request" and run["path"] == WORKFLOW
            and run["repository"]["full_name"] == repository and (run.get("head_repository") or {}).get("id") == repo_id
            and run["display_title"] in {PR_RUN_TITLE.format(number, revision), LEGACY_RUN_TITLE.format(number, revision)}
            and run["head_sha"] == head
            and any(pr["number"] == number and (pr["base"].get("repo") or {}).get("id") == repo_id
                    and (pr["head"].get("repo") or {}).get("id") == repo_id and pr["head"]["ref"] == run["head_branch"]
                    and pr["base"]["sha"] == base and pr["head"]["sha"] == head for pr in run["pull_requests"]))


def workflow_jobs(job_list, api):
    response = api(job_list)
    jobs = response["jobs"]
    for page in range(2, (response["total_count"] + 99) // 100 + 1):
        jobs.extend(api(f"{job_list}&page={page}")["jobs"])
    return jobs


def attempt_jobs(run, api):
    return workflow_jobs(f'actions/runs/{run["id"]}/attempts/{run["run_attempt"]}/jobs?per_page=100', api)


def published_run(repository, revision, release, expected_run, api, deadline, expected_pr=None, full_suite=False):
    """Wait for a publication from this checkout; only an absent receipt is provisional."""
    receipt = None
    last_unpublished = None
    checked_attempt = None
    next_job_check = 0
    workflow_runs = f"actions/workflows/{Path(WORKFLOW).name}/runs"
    if expected_pr is not None:
        require(type(expected_pr) is int and expected_pr > 0, "Invalid expected pull request")
        merge = api(f"commits/{revision}")
        parents = [p["sha"] for p in merge["parents"]]
        require(merge["sha"] == revision and len(parents) == 2, "Expected an Azure PR merge with two parents")
        lookup = f"{workflow_runs}?event=pull_request&head_sha={parents[1]}&per_page=100"
    else:
        # The upstream tag can start the suite by push or explicit dispatch.
        # Older single-disk releases always used a dispatch.
        event = "" if full_suite else "event=workflow_dispatch&"
        lookup = f"{workflow_runs}?{event}head_sha={revision}&branch=bazel-t0-{revision}&per_page=1"
    while True:
        if receipt is None:
            try:
                receipt = producer_receipt(f"{release}/producer.json")
            except HTTPError as error:
                if error.code != 404 or deadline is None:
                    raise
                error.close()
            else:
                require(receipt["repository"] == repository and receipt["revision"] == revision,
                        "Producer receipt identifies a different repository or source revision")
                require(type(receipt["run_id"]) is int and receipt["run_id"] > 0
                        and (expected_run is None or receipt["run_id"] == expected_run), "Unexpected producer run ID")

                if expected_pr is not None:
                    require(receipt.get("pull_request") == expected_pr, "Unexpected producer pull request")
                    require([receipt.get("base_sha"), receipt.get("head_sha")] == parents,
                            "Receipt parents differ from the Azure merge commit")
                else:
                    require("pull_request" not in receipt, "Expected a tagged build receipt")
        run_id = receipt["run_id"] if receipt is not None else expected_run
        if run_id is not None:
            run = api(f"actions/runs/{run_id}")
            require(run["id"] == run_id, "Unexpected producer run ID")
        else:
            runs = api(lookup)["workflow_runs"]
            if expected_pr is not None:
                # Ignore PRs sharing a head commit and previous runs tested against a different base.
                runs = [r for r in runs if matches_pr_run(r, repository, expected_pr, revision, parents)]
            run = next(iter(runs), None)

        status = f"Waiting for a test image producer for {repository} at {revision}"
        if run is not None:
            if expected_pr is not None:
                require(matches_pr_run(run, repository, expected_pr, revision, parents),
                        "Workflow run does not match the same-repository pull request and merge")
            else:
                tag_push = (full_suite and repository == UPSTREAM and run["event"] == "push"
                            and run.get("display_title") == TAG_RUN_TITLE.format(revision))
                require(run["repository"]["full_name"] == repository
                        and run["head_repository"]["id"] == run["repository"]["id"]
                        and run["path"] == WORKFLOW and (tag_push or run["event"] == "workflow_dispatch"),
                        "Unexpected producer repository or workflow")
                require(run["head_sha"] == revision, "Producer commit differs from the Azure checkout")
                require(run["head_branch"] == f"bazel-t0-{revision}", "Unexpected producer ref")
            status = f"https://github.com/{repository}/actions/runs/{run['id']} ({run['status']})"
            if receipt is not None:
                require(receipt["run_attempt"] == run["run_attempt"], "Release receipt differs from GitHub's attempt")
            if run["status"] == "completed":
                require(run["conclusion"] == "success",
                        f"Producer run {run['id']} has not passed ({run['conclusion']})")
                if receipt is not None:
                    if expected_pr is None and full_suite and repository == UPSTREAM:
                        # The image build can outlast the approval checked when Azure selected this route.
                        ref = f"tags/bazel-t0-{revision}"
                        require(commit_ref(api(f"git/ref/{ref}"), ref, revision),
                                "Upstream approval tag no longer matches the Azure checkout")
                    return receipt, run
                # The job may have published between the release 404 and the run status request.
                attempt = (run["id"], run["run_attempt"])
                require(attempt != last_unpublished, f"Successful producer run {run['id']} has no release receipt")
                last_unpublished = attempt
                status += "; waiting for its release receipt"
            elif (expected_pr is not None or full_suite) and run["status"] == "in_progress" and deadline is not None:
                attempt = (run["id"], run["run_attempt"])
                now = time.monotonic()
                if attempt != checked_attempt or now >= next_job_check:
                    # Unrelated validators may keep a run active after its disk job fails.
                    producers = (JOB, VPP_JOB, SUITE_PUBLISH_JOB) if full_suite else (JOB, PUBLISH_JOB)
                    for job in attempt_jobs(run, api):
                        if job["name"] in producers and job["status"] == "completed":
                            require(job["conclusion"] == "success",
                                    f"Producer run {run['id']}: {job['name']} finished with {job['conclusion']}")
                    checked_attempt = attempt
                    next_job_check = now + 600
        if deadline is None:
            raise ValueError(f"Producer has not passed: {status}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Timed out waiting for {repository} at {revision}: {status}")
        delay = min(120, remaining)
        print(f"{status}; checking again in {delay:.0f}s", flush=True)
        time.sleep(delay)


def select_artifact(run, api):
    """Tie the artifact to a successful, boot-tested single-ASIC FIPS/DHCP run."""
    run_id = run["id"]
    run_path = f"actions/runs/{run_id}"
    jobs = attempt_jobs(run, api)
    if run["event"] == "pull_request":
        # The hosted publisher enforces the repository's opt-in PR branch before it can write a release.
        require(any(job["name"] == PUBLISH_JOB and job["conclusion"] == "success"
                    for job in jobs), "Missing successful PR disk publisher")
    producers = [job for job in jobs if job["name"] == JOB and job["conclusion"] == "success"]
    require(len(producers) == 1, "Expected one successful VS installer job")
    job = producers[0]
    successful = {step["name"] for step in job["steps"] if step["conclusion"] == "success"}
    require(STEPS <= successful, f"Missing successful producer steps: {sorted(STEPS - successful)}")

    artifacts = api(f"{run_path}/artifacts?name={ARTIFACT}&per_page=100")["artifacts"]
    matches = [item for item in artifacts if item["name"] == ARTIFACT and not item["expired"]]
    require(len(matches) == 1, "Expected one available T0 disk artifact")
    artifact = matches[0]
    source = artifact["workflow_run"]
    require(source["id"] == run_id and source["head_sha"] == run["head_sha"]
            and source["repository_id"] == run["repository"]["id"],
            "Artifact does not belong to the selected run")
    # GitHub lists artifacts across all attempts of a workflow run. The upload
    # step timestamps distinguish this attempt from a previous run of the job.
    upload = next(step for step in job["steps"] if step["name"] == UPLOAD_STEP)
    uploaded = datetime.fromisoformat(artifact["created_at"].replace("Z", "+00:00"))
    start = datetime.fromisoformat(upload["started_at"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(upload["completed_at"].replace("Z", "+00:00"))
    require(start <= uploaded <= end, "Artifact was not created during this attempt's upload step")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", artifact.get("digest") or ""),
            "GitHub did not supply the artifact SHA-256")
    return artifact, run["run_attempt"], job["id"]


def open_release_asset(url):
    """The release transport is public; no Azure or GitHub credential is needed."""
    try:
        return open_https(url, "github.com", timeout=180)
    except HTTPError as error:
        if error.code not in (301, 302, 307, 308):
            raise
        location = error.headers["Location"]
        error.close()
        origin = urlsplit(location).hostname or ""
        require(origin in {"release-assets.githubusercontent.com", "objects.githubusercontent.com"},
                "Unexpected GitHub release asset origin")
        return open_https(location, origin, timeout=180)


def producer_receipt(url):
    """Read the bounded release receipt for one exact revision."""
    with open_release_asset(url) as response:
        data = response.read(16 * 1024 + 1)
    require(len(data) <= 16 * 1024, "Oversized producer receipt")
    return json.loads(data)


def github_json(url, deadline):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "SONiC-Azure-VS"}
    while True:
        try:
            with open_https(url, "api.github.com", timeout=60, headers=headers) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code in (403, 429) and error.headers.get("X-RateLimit-Remaining") == "0":
                delay = max(1, int(error.headers["X-RateLimit-Reset"]) - int(time.time()) + 1)
            elif error.code in (429, 500, 502, 503, 504):
                delay = max(1, int(error.headers.get("Retry-After", 30)))
            else:
                raise
            if time.monotonic() + delay >= deadline:
                raise
            error.close()
            print(f"GitHub metadata returned {error.code}; retrying in {delay}s", flush=True)
            time.sleep(delay)


def unpack_disk(archive, revision, output):
    """Read only the three known members without extracting archive paths."""
    with ZipFile(archive) as bundle:
        names = bundle.namelist()
        for leaf in ("revision.txt", "SHA256SUMS", DISK):
            require(names.count(leaf) == 1, f"Missing or duplicate {leaf} in T0 artifact")
        for leaf in ("revision.txt", "SHA256SUMS"):
            require(bundle.getinfo(leaf).file_size <= 256, f"Oversized {leaf}")
        require(bundle.read("revision.txt") == (revision + "\n").encode(),
                "Disk source revision differs from the Azure checkout")
        checksums = bundle.read("SHA256SUMS").decode("ascii")
        match = re.fullmatch(r"([0-9a-f]{64})  sonic-vs\.img\.gz\n", checksums)
        require(match, "Invalid disk checksum manifest")
        digest = hashlib.sha256()
        with bundle.open(DISK) as source, (output / DISK).open("xb") as destination:
            copy_with_hash(source, destination, bundle.getinfo(DISK).file_size, digest)
        actual = digest.hexdigest()
        require(actual == match[1], "Disk SHA-256 differs from the producer manifest")
    return actual


def import_group(group, output, repository, revision, release, receipt, run, api):
    """Publish a complete Azure artifact group only after every raw upload matches its producer."""
    require(receipt.get("schema") == 2, "Expected a full VS test image publication")
    ids = receipt.get("artifacts", {})
    names = {p.filename for products in PRODUCTS.values() for p in products}
    require(isinstance(ids, dict) and set(ids) == names and
            all(type(i) is int and i > 0 for i in ids.values()) and len(set(ids.values())) == len(ids),
            "Incomplete or duplicate test image artifact IDs")
    # GitHub's "latest" filter omits successful jobs that a failed-jobs retry reused.
    jobs = workflow_jobs(f'actions/runs/{run["id"]}/jobs?filter=all&per_page=100', api)
    def last_successful_job(name):
        matching = [job for job in jobs if job["name"] == name]
        require(matching, f"Missing job: {name}")
        attempt = max(job["run_attempt"] for job in matching)
        current = [job for job in matching if job["run_attempt"] == attempt]
        require(len(current) == 1 and current[0]["conclusion"] == "success",
                f"Missing successful job in attempt {attempt}: {name}")
        return current[0]
    publisher = last_successful_job(SUITE_PUBLISH_JOB)
    require(publisher["run_attempt"] == run["run_attempt"], "Wrong publisher attempt")
    records = {}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".vs-import-", dir=output.parent) as tmp:
        stage = Path(tmp) / "target"
        stage.mkdir()
        for product in PRODUCTS[group]:
            job = last_successful_job(product.job)
            passed = {step["name"]: step for step in job["steps"] if step["conclusion"] == "success"}
            require(all(name in passed for name in (*product.build_steps, product.upload_step)),
                    f"Missing build or upload step for {product.filename}")
            upload = passed[product.upload_step]
            artifact_id = ids[product.filename]
            artifact = api(f"actions/artifacts/{artifact_id}")
            source = artifact["workflow_run"]
            require(artifact["id"] == artifact_id and artifact["name"] == product.filename and
                    artifact["expired"] is False and source["repository_id"] == run["repository"]["id"] and
                    source["id"] == run["id"] and source["head_sha"] == run["head_sha"],
                    f"Wrong Actions artifact for {product.filename}")
            created = datetime.fromisoformat(artifact["created_at"].replace("Z", "+00:00"))
            start = datetime.fromisoformat(upload["started_at"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(upload["completed_at"].replace("Z", "+00:00"))
            require(start <= created <= end, f"{product.filename} was not uploaded by the selected job")
            require(re.fullmatch(r"sha256:[0-9a-f]{64}", artifact.get("digest") or ""),
                    f"Missing GitHub digest for {product.filename}")
            digest = download_asset(release, product.filename, artifact, stage / product.filename)
            records[product.filename] = {"sha256": digest, "bytes": artifact["size_in_bytes"],
                                         "artifact_id": artifact_id, "job_id": job["id"]}
        evidence = {"repository": repository, "revision": revision, "run_id": run["id"],
                    "run_attempt": run["run_attempt"], "artifacts": records}
        (stage / "vs-disk-source.json").write_text(json.dumps(evidence, indent=2) + "\n")
        stage.replace(output)
    print(json.dumps(evidence))


def import_disk(repository, revision, output, *, run_id=None, wait_minutes=0, pull_request=None, group=None):
    """An omitted output waits for the complete image publication without downloading its files."""
    require(re.fullmatch(r"[A-Za-z0-9-]+/sonic-buildimage", repository), "Invalid producer repository")
    require(re.fullmatch(r"[0-9a-f]{40}", revision), "Expected a full Azure checkout revision")
    full_suite = group is not None or output is None
    # A same-repository PR and a tag build can test the same merge SHA. Each
    # publishes its own receipt. Legacy standalone disks keep the original tag.
    tag = f"bazel-t0-{revision}"
    if full_suite and pull_request is not None:
        tag = f"bazel-t0-pr-{pull_request}-{revision}"
    release = f"https://github.com/{repository}/releases/download/{tag}"
    require(wait_minutes >= 0, "Wait duration cannot be negative")
    deadline = time.monotonic() + wait_minutes * 60 if wait_minutes else None

    def api(path):
        url = f"https://api.github.com/repos/{repository}/{path}"
        return github_json(url, deadline if deadline is not None else time.monotonic() + 60)

    receipt, run = published_run(repository, revision, release, run_id, api, deadline, pull_request,
                                 full_suite=full_suite)
    if output is None:
        require(receipt.get("schema") == 2, "Expected a full VS test image publication")
        print(f"Producer {repository}/actions/runs/{run['id']} passed for {revision}", flush=True)
        return
    if group is not None:
        return import_group(group, output, repository, revision, release, receipt, run, api)
    run_id = run["id"]
    artifact, attempt, job_id = select_artifact(run, api)
    require(receipt["artifact_id"] == artifact["id"], "Release receipt differs from GitHub's artifact")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".vs-import-", dir=output.parent) as tmp:
        archive = Path(tmp) / "artifact.zip"
        digest = download_archive(release, artifact, archive)
        stage = Path(tmp) / "target"
        stage.mkdir()
        disk_sha = unpack_disk(archive, revision, stage)
        verified = {"repository": repository, "run_id": run_id, "run_attempt": attempt, "job_id": job_id,
                    "artifact_id": artifact["id"], "artifact_sha256": digest, "revision": revision,
                    "disk": DISK, "disk_sha256": disk_sha, "disk_bytes": (stage / DISK).stat().st_size}
        (stage / "vs-disk-source.json").write_text(json.dumps(verified, indent=2) + "\n")
        stage.replace(output)
    print(json.dumps(verified))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, help="Trusted producer selected by the Azure pipeline")
    parser.add_argument("--run-id", type=int, help="Optionally require a specific GitHub Actions run")
    parser.add_argument("--revision", required=True, help="Exact Azure checkout commit")
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path, help="New or empty Azure staging directory")
    destination.add_argument("--wait-only", action="store_true", help="Wait for the full image publication without downloading")
    parser.add_argument("--group", choices=PRODUCTS, help="Full Azure VS or VPP artifact group")
    parser.add_argument("--wait-minutes", type=int, default=0, help="Minutes to wait for this revision to be published")
    parser.add_argument("--pull-request", type=int, help="PR number when Azure and the producer share a repository")
    args = parser.parse_args()
    import_disk(args.repository, args.revision, args.output, run_id=args.run_id, wait_minutes=args.wait_minutes,
                pull_request=args.pull_request, group=args.group)
