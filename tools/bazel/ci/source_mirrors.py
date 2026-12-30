#!/usr/bin/env python3
"""Reuse the registry's verified source mirrors with Bazel's normal downloader."""

import argparse
import hashlib
from http.client import IncompleteRead
from pathlib import Path
import random
import sys
import time
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from tools.bazel.ci.https_download import open_https

URL = "https://raw.githubusercontent.com/sonic-net/sonic-bazel-registry/2d897e0a1317f24836f9a11ad8416ec3716c16da/ci/source_mirrors.cfg"
SHA256 = "c28e6882aa9ebed84fd32586112e5fbfe9684af4e4aaa9942170919a3cbd308e"
SNAPSHOT_FIRST = (rb"rewrite snapshot\.debian\.org/(archive/(?:debian|debian-security)/"
                  rb"[0-9]{8}T[0-9]{6}Z/.+) https://snapshot.debian.org/$1" + b"\n")


def verify(configuration):
    """Accept only the selected shared policy; source hashes remain Bazel inputs."""
    if hashlib.sha256(configuration).hexdigest() != SHA256:
        raise ValueError("Source mirror configuration checksum mismatch")
    return configuration


def download():
    for attempt in range(4):
        try:
            with open_https(URL, "raw.githubusercontent.com", timeout=60) as response:
                configuration = response.read()
        except (URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
            if isinstance(error, HTTPError):
                if error.code not in (408, 429, 500, 502, 503, 504):
                    raise
                reason = f"HTTP {error.code}"
                error.close()
            else:
                reason = type(error).__name__
            if attempt == 3:
                raise
            delay = 2 ** attempt + random.uniform(0, 1)
            print(f"Source mirror configuration download failed ({reason}); "
                  f"retrying in {delay:.1f}s (attempt {attempt + 2}/4)",
                  file=sys.stderr)
            time.sleep(delay)
        else:
            return verify(configuration)


def prepare(output, local=ROOT / "tools/bazel/debian_mirrors.cfg", *, prefer_debian_snapshot=False):
    """Retain the public upstream routes in the verified registry configuration."""
    # This revision also carries optional copies from the staging fork. Use
    # the canonical URL or public distribution mirror for each pinned input.
    shared = b"".join(line for line in download().splitlines(keepends=True)
                      if b"https://github.com/securely1g/" not in line)
    configuration = local.read_bytes() + b"\n" + shared
    if prefer_debian_snapshot:
        configuration = SNAPSHOT_FIRST + configuration
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(configuration)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prefer-debian-snapshot", action="store_true",
                        help="Try the original timestamped Debian and security URLs first.")
    args = parser.parse_args()
    prepare(args.output, prefer_debian_snapshot=args.prefer_debian_snapshot)


if __name__ == "__main__":
    main()
