#!/usr/bin/env python3
"""
sbom_license_lookup.py — licenses of Rust, Go and Python packages.

A binary names the crates and modules compiled into it but not their
licenses, and their sources are absent when a .deb comes from the build
cache or was built elsewhere (Docker, otelcol-contrib). deps.dev has the
license of each published version. Used by build_sbom.py.
"""

import http.client
import json
import os
import urllib.request

import sbom_resolve_licenses

URL = "https://api.deps.dev/v3alpha/versionbatch"
SYSTEMS = {"cargo": "CARGO", "golang": "GO", "pypi": "PYPI"}
BATCH = 100  # the most answers in one page of a reply
TIMEOUT_SECS = 30


NON_STANDARD = "LicenseRef-non-standard"


def _expression(licenses: list, lmap) -> str:
    """SPDX for deps.dev's list, where every entry applies."""
    ids = [NON_STANDARD if x == "non-standard" else lmap.lookup(x) or x
           for x in licenses]
    if set(ids) <= {NON_STANDARD}:
        return ""
    return sbom_resolve_licenses._join("AND", ids)


def _fetch(batch: list) -> dict:
    """``{package: [license]}`` for the ones deps.dev has a license for."""
    body = {"requests": [
        {"versionKey": {"system": SYSTEMS[eco], "name": name,
                        "version": version}}
        for eco, name, version in batch]}
    request = urllib.request.Request(
        URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    # URL is a constant.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECS) as r:
        responses = json.load(r)["responses"]
    if len(responses) != len(batch):
        raise ValueError(f"{len(responses)} answers for {len(batch)} packages")
    return {"\t".join(package): answer["version"]["licenses"]
            for package, answer in zip(batch, responses)
            if answer.get("version", {}).get("licenses")}


def lookup(packages: list, cache_file: str) -> tuple:
    """``({(ecosystem, name, version): SPDX expression}, error)``.

    ``cache_file`` keeps deps.dev's own names, so an edit to the license
    map takes effect. After a failed request the rest is left unanswered.
    """
    try:
        with open(cache_file) as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    todo = sorted({p for p in packages if "\t".join(p) not in cache})
    error = ""
    try:
        for i in range(0, len(todo), BATCH):
            cache.update(_fetch(todo[i:i + BATCH]))
    except (OSError, http.client.HTTPException, ValueError, KeyError,
            TypeError, AttributeError) as e:
        error = f"{type(e).__name__}: {e}"
    if todo:
        # Another image's SBOM can be writing the same cache.
        tmp = f"{cache_file}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(cache, f, indent=1, sort_keys=True)
            os.replace(tmp, cache_file)
        except OSError as e:
            error = error or f"{type(e).__name__}: {e}"
    lmap = sbom_resolve_licenses.LicenseMap(
        sbom_resolve_licenses.DEFAULT_LICENSE_MAP)
    found = {p: _expression(cache.get("\t".join(p), []), lmap)
             for p in packages}
    return {p: spdx for p, spdx in found.items() if spdx}, error
