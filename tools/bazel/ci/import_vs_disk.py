"""Verify a GitHub Actions VS disk and stage it for the current Azure build."""

import argparse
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
PREFIX = "artifacts/t0/"
WORKFLOW = ".github/workflows/bazel-image-rules.yml"
JOB = "Native Bazel VS installer (AMD64)"
UPLOAD_STEP = "Retain the acceptance results"
STEPS = {
    "Select the Azure T0 installer configuration",
    "Build the complete VS AMD64 Trixie FIPS DASH runtime installer",
    "Verify the produced installer contents and installation layout",
    "Install and boot the T0 disk",
    UPLOAD_STEP,
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def copy_with_hash(source, destination, expected_size):
    size = 0
    digest = hashlib.sha256()
    for chunk in iter(lambda: source.read(1024 * 1024), b""):
        size += len(chunk)
        require(size <= expected_size, "Download exceeds the expected size")
        digest.update(chunk)
        destination.write(chunk)
    require(size == expected_size, "Incomplete download")
    return digest.hexdigest()


def select_artifact(repository, run_id, revision, api, deadline):
    """Tie the artifact to a successful, boot-tested single-ASIC FIPS/DHCP run."""
    run_path = f"actions/runs/{run_id}"
    run = api(run_path)
    require(run["id"] == run_id and run["repository"]["full_name"] == repository
            and run["head_repository"]["id"] == run["repository"]["id"]
            and run["event"] == "workflow_dispatch" and run["path"] == WORKFLOW,
            "Unexpected producer repository or workflow")
    require(run["head_sha"] == revision, "Workflow dispatch commit differs from the Azure checkout")
    # The mirror publishes its receipt before GitHub can close the workflow.
    while run["status"] != "completed":
        remaining = deadline - time.monotonic()
        require(remaining > 0, "Timed out waiting for the producer workflow to finish")
        print(f"Waiting for GitHub Actions run {run_id} to finish", flush=True)
        time.sleep(min(30, remaining))
        run = api(run_path)
    require(run["conclusion"] == "success", "The producer workflow has not passed")
    jobs = api(f'{run_path}/attempts/{run["run_attempt"]}/jobs?per_page=100')["jobs"]
    producers = [job for job in jobs if job["name"] == JOB and job["conclusion"] == "success"]
    require(len(producers) == 1, "Expected one successful native VS installer job")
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


def producer_receipt(url, wait_seconds):
    """Azure PR validation can start before the GitHub producer publishes the disk."""
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            with open_release_asset(url) as response:
                data = response.read(16 * 1024 + 1)
            require(len(data) <= 16 * 1024, "Oversized producer receipt")
            return json.loads(data)
        except HTTPError as error:
            remaining = deadline - time.monotonic()
            if error.code not in (404, 429, 500, 502, 503, 504) or remaining <= 0:
                raise
            error.close()
            print(f"Waiting for GitHub producer receipt ({error.code})", flush=True)
            time.sleep(min(60, remaining))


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
            require(names.count(PREFIX + leaf) == 1, f"Missing or duplicate {leaf} in T0 artifact")
        for leaf in ("revision.txt", "SHA256SUMS"):
            require(bundle.getinfo(PREFIX + leaf).file_size <= 256, f"Oversized {leaf}")
        require(bundle.read(PREFIX + "revision.txt") == (revision + "\n").encode(),
                "Disk source revision differs from the Azure checkout")
        checksums = bundle.read(PREFIX + "SHA256SUMS").decode("ascii")
        match = re.fullmatch(r"([0-9a-f]{64})  sonic-vs\.img\.gz\n", checksums)
        require(match, "Invalid disk checksum manifest")
        with bundle.open(PREFIX + DISK) as source, (output / DISK).open("xb") as destination:
            actual = copy_with_hash(source, destination, bundle.getinfo(PREFIX + DISK).file_size)
        require(actual == match[1], "Disk SHA-256 differs from the producer manifest")
    return actual


def import_disk(repository, revision, output, *, run_id=None, wait_seconds=3 * 3600):
    require(re.fullmatch(r"[A-Za-z0-9-]+/sonic-buildimage", repository), "Invalid producer repository")
    require(re.fullmatch(r"[0-9a-f]{40}", revision), "Expected a full Azure checkout revision")
    release = f"https://github.com/{repository}/releases/download/bazel-t0-{revision}"
    deadline = time.monotonic() + wait_seconds
    receipt = producer_receipt(f"{release}/producer.json", wait_seconds)
    require(receipt["repository"] == repository and receipt["revision"] == revision,
            "Producer receipt identifies a different repository or source revision")
    require(type(receipt["run_id"]) is int and receipt["run_id"] > 0
            and (run_id is None or receipt["run_id"] == run_id), "Unexpected producer run ID")
    run_id = receipt["run_id"]

    def api(path):
        url = f"https://api.github.com/repos/{repository}/{path}"
        return github_json(url, deadline)

    artifact, attempt, job_id = select_artifact(repository, run_id, revision, api, deadline)
    require(receipt["run_attempt"] == attempt and receipt["artifact_id"] == artifact["id"],
            "Release receipt differs from GitHub's successful attempt or artifact")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".vs-import-", dir=output.parent) as tmp:
        archive = Path(tmp) / "artifact.zip"
        with open_release_asset(f"{release}/{ARTIFACT}.zip") as source, archive.open("wb") as destination:
            digest = copy_with_hash(source, destination, artifact["size_in_bytes"])
        require("sha256:" + digest == artifact["digest"], "Release ZIP differs from GitHub's artifact SHA-256")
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
    parser.add_argument("--output", required=True, type=Path, help="New or empty Azure staging directory")
    args = parser.parse_args()
    import_disk(args.repository, args.revision, args.output, run_id=args.run_id)
