"""Check the registries and source URLs recorded by an image build."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
from urllib.parse import unquote, urlsplit

from tools.bazel.ci.https_download import open_https


SONIC = "https://raw.githubusercontent.com/sonic-net/sonic-bazel-registry"
SONIC_REGISTRY = re.escape(SONIC) + r"/(?:main|[0-9a-f]{40})"
REGISTRY_PATH = re.compile(
    r"^(?:https://bcr\.bazel\.build|"
    + SONIC_REGISTRY + r")/"
    r"(?:bazel_registry\.json|modules/[a-z0-9._-]+/[^/?#]+/(?:MODULE\.bazel|source\.json))$"
)
GITHUB_HOSTS = {
    "github.com", "www.github.com", "api.github.com",
    "raw.githubusercontent.com", "codeload.github.com", "objects.githubusercontent.com",
}


def check_config(path):
    """Return the allowed registry declarations in their configured order."""
    registries = []
    # A fallback registry can remain unused and never appear in a Bazel lock.
    for line in path.read_text().replace("\\\n", " ").splitlines():
        tokens = iter(shlex.split(line, comments=True))
        for token in tokens:
            if token == "--registry":
                url = next(tokens, "")
            elif token.startswith("--registry="):
                url = token.partition("=")[2]
            else:
                continue
            url = url.rstrip("/")
            if url != "https://bcr.bazel.build" and not re.fullmatch(SONIC_REGISTRY, url):
                raise ValueError(f"{path}: unexpected configured registry: {url}")
            registries.append(url)
    return registries


def check_urls(value):
    if isinstance(value, dict):
        for item in value.values():
            check_urls(item)
    elif isinstance(value, list):
        for item in value:
            check_urls(item)
    elif isinstance(value, str) and value.startswith(("https://", "http://", "git://", "ssh://")):
        url = urlsplit(value)
        if url.hostname in GITHUB_HOSTS:
            parts = unquote(url.path).strip("/").casefold().split("/")
            if url.hostname == "api.github.com" and parts[:1] == ["repos"]:
                parts = parts[1:]
            if parts[:1] == ["securely1g"]:
                raise ValueError(f"personal source URL: {url.hostname}{url.path}")


def fetch(url):
    with open_https(url, urlsplit(url).hostname, timeout=45) as response:
        return response.read()


def buildimage_revision(module, url):
    """Recognize this repository even when a manifest names it through a mirror."""
    parsed = urlsplit(url)
    if parsed.hostname not in GITHUB_HOSTS:
        return None
    parts = unquote(parsed.path).strip("/").split("/")
    if parsed.hostname == "api.github.com" and parts[:1] == ["repos"]:
        parts = parts[1:]
    if [p.lower() for p in parts[:2]] != ["sonic-net", "sonic-buildimage"]:
        return None
    route = "/".join(parts[2:])
    match = None
    if parsed.hostname == "codeload.github.com":
        match = re.fullmatch(r"(?:tar\.gz|zip)/([0-9a-f]{40})", route)
    elif parsed.hostname in ("github.com", "www.github.com"):
        match = re.fullmatch(r"archive/([0-9a-f]{40})\.(?:tar\.gz|zip)", route)
    if not match or parsed.scheme != "https" or parsed.netloc.lower() != parsed.hostname or parsed.query or parsed.fragment:
        raise ValueError(f"{module}: expected a buildimage archive pinned to a full Git commit: {url}")
    return match[1]


def check_buildimage_sources(manifests, checkout):
    """Compare the archived source directory before registry overlays with the tested commit."""
    git = ["git", "-C", str(checkout)]
    modules = []
    for entry in manifests:
        module, source = entry["module"], entry["source"]
        urls = [source["url"], *source.get("mirror_urls", [])]
        revisions = {pin for url in urls if (pin := buildimage_revision(module, url))}
        if not revisions:
            continue
        if len(revisions) != 1:
            raise ValueError(f"{module}: buildimage archive and mirrors name different commits")
        pin = revisions.pop()
        archive_root = f"sonic-buildimage-{pin}/"
        prefix = source.get("strip_prefix", "")
        path = prefix.removeprefix(archive_root)
        # The PR workflow watches src/**. Require an explicit change to both
        # the workflow and this check before accepting sources elsewhere.
        if (path == prefix or not re.fullmatch(r"src/(?:[A-Za-z0-9._+-]+/)*[A-Za-z0-9._+-]+", path)
                or any(part in (".", "..") for part in path.split("/"))):
            raise ValueError(f"{module}: unexpected buildimage source strip_prefix: {prefix}")
        modules.append((module, pin, path))

    # Actions normally checks out only the tested commit. Fetch just the
    # missing snapshots from the official repository, without tags or submodules.
    missing = [pin for pin in sorted({pin for _, pin, _ in modules})
               if subprocess.run([*git, "cat-file", "-e", pin + "^{commit}"],
                                 stderr=subprocess.DEVNULL).returncode]
    if missing:
        subprocess.run([*git, "fetch", "--depth=1", "--no-tags", "--no-recurse-submodules",
                        "--no-write-fetch-head",
                        "https://github.com/sonic-net/sonic-buildimage.git", *missing], check=True)

    for module, pin, path in modules:
        trees = [subprocess.check_output([*git, "ls-tree", "--full-tree", "--format=%(objecttype) %(objectname)",
                                          ref, "--", path], text=True).strip() for ref in (pin, "HEAD")]
        if not trees[0].startswith("tree ") or trees[0] != trees[1]:
            raise ValueError(f"{module}: {path} differs from its published buildimage source or is missing. "
                             f"Inspect 'git diff {pin} HEAD -- {path}' and update the module pin.")
    return len(modules)


def check_lock(lock, read=fetch, *, sonic_manifests=None, buildimage_checkout=None):
    hashes = lock["registryFileHashes"]
    for url in hashes:
        if not REGISTRY_PATH.fullmatch(url):
            raise ValueError(f"unexpected registry lookup: {url}")
    sources = [(url, digest) for url, digest in hashes.items()
               if url.endswith("/source.json") and digest != "not found"]
    if not sources:
        raise ValueError("the build lock has no resolved source manifests")

    def check_manifest(source):
        url, digest = source
        data = read(url)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"source manifest changed since build: {url}")
        manifest = json.loads(data)
        check_urls(manifest)
        if url.startswith(SONIC + "/"):
            module = url.split("/modules/", 1)[1].split("/", 1)[0]
            return {"module": module, "source": manifest}

    with ThreadPoolExecutor(max_workers=8) as pool:
        verified = [entry for entry in pool.map(check_manifest, sources) if entry]
    check_urls(lock["moduleExtensions"])
    if buildimage_checkout is not None:
        count = check_buildimage_sources(verified, buildimage_checkout)
        print(f"Checked {count} registry source directories against the buildimage checkout.")
    if sonic_manifests is not None:
        sonic_manifests.write_text(json.dumps(verified, indent=2) + "\n")
    return len(sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock", type=Path)
    parser.add_argument("--config", type=Path, nargs="+", default=[],
                        help="also check unused registry fallbacks in these Bazel rc files")
    parser.add_argument("--sonic-manifests", type=Path,
                        help="write verified SONiC registry entries for the upstream origin checker")
    args = parser.parse_args()
    for config in args.config:
        check_config(config)
    count = check_lock(json.loads(args.lock.read_bytes()), sonic_manifests=args.sonic_manifests,
                       buildimage_checkout=Path.cwd())
    print(f"Checked {count} resolved source manifests and the recorded module extensions.")
