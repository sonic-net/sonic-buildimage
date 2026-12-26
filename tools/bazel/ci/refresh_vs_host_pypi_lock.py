#!/usr/bin/env python3
"""Refresh the configured-host PyPI lock after the host-image pins change.

The lock keeps its package set; each entry is moved to the version pinned in
the host-image constraints and to the PyPI archive pip would select on the
stock CPython 3.13 AMD64 Trixie VS host.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.bazel.ci import vs_host_pypi as pypi
from tools.bazel.ci.https_download import open_https

PYTHON = (3, 13)
# CPython shipped by Debian Trixie, used to evaluate Requires-Python.
PYTHON_VERSION = (3, 13, 5)
GLIBC = (2, 41)
LEGACY_MANYLINUX = {"manylinux1": (2, 5), "manylinux2010": (2, 12), "manylinux2014": (2, 17)}
HEADER = (
    "# PyPI archives for the stock CPython 3.13 AMD64 Trixie VS host.\n"
    "# requirement SHA-256 URL\n"
)


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def supported_tags():
    """Return {(python, abi, platform): rank} in pip's preference order."""
    major, minor = PYTHON
    platforms = [f"manylinux_{GLIBC[0]}_{glibc}_x86_64" for glibc in range(GLIBC[1], -1, -1)]
    for legacy, glibc in LEGACY_MANYLINUX.items():
        platforms.insert(platforms.index(f"manylinux_{glibc[0]}_{glibc[1]}_x86_64") + 1, f"{legacy}_x86_64")
    platforms.append("linux_x86_64")
    cpython = f"cp{major}{minor}"
    tags = [(cpython, cpython, platform) for platform in platforms]
    tags += [(cpython, "abi3", platform) for platform in platforms]
    tags += [(cpython, "none", platform) for platform in platforms]
    for older in range(minor - 1, 1, -1):
        tags += [(f"cp{major}{older}", "abi3", platform) for platform in platforms]
    generic = [f"py{major}{minor}", f"py{major}"] + [f"py{major}{older}" for older in range(minor - 1, -1, -1)]
    for python in generic:
        tags += [(python, "none", platform) for platform in platforms]
    tags.append((cpython, "none", "any"))
    tags += [(python, "none", "any") for python in generic]
    return {tag: rank for rank, tag in enumerate(tags)}


def _release(version):
    match = re.match(r"\d+(?:\.\d+)*", version)
    if not match:
        raise ValueError(f"unsupported version in Requires-Python: {version}")
    return tuple(int(part) for part in match.group().split("."))


def _compare(left, right):
    width = max(len(left), len(right))
    left, right = (value + (0,) * (width - len(value)) for value in (left, right))
    return (left > right) - (left < right)


def python_supported(requires_python, version=PYTHON_VERSION):
    """Evaluate a Requires-Python specifier set against the host interpreter."""
    for clause in (requires_python or "").split(","):
        clause = clause.strip()
        if not clause:
            continue
        match = re.fullmatch(r"(~=|===|==|!=|<=|>=|<|>)\s*(\S+)", clause)
        if not match:
            raise ValueError(f"unsupported Requires-Python clause: {clause}")
        operator, target = match.groups()
        if operator in ("==", "!=") and target.endswith(".*"):
            prefix = _release(target[:-2])
            matched = version[:len(prefix)] == prefix
            satisfied = matched if operator == "==" else not matched
        elif operator == "~=":
            release = _release(target)
            if len(release) < 2:
                raise ValueError(f"unsupported Requires-Python clause: {clause}")
            satisfied = _compare(version, release) >= 0 and version[:len(release) - 1] == release[:-1]
        elif operator == "===":
            satisfied = target == ".".join(map(str, version))
        else:
            order = _compare(version, _release(target))
            satisfied = {"==": order == 0, "!=": order != 0, "<=": order <= 0,
                         ">=": order >= 0, "<": order < 0, ">": order > 0}[operator]
        if not satisfied:
            return False
    return True


def wheel_rank(filename, ranks):
    """Return (compatibility rank, build tag) for a wheel, or None if it cannot install."""
    parts = filename[:-len(".whl")].split("-")
    if len(parts) not in (5, 6):
        return None
    pythons, abis, platforms = (part.split(".") for part in parts[-3:])
    matches = [ranks[(python, abi, platform)] for python in pythons for abi in abis for platform in platforms
               if (python, abi, platform) in ranks]
    if not matches:
        return None
    build = ()
    if len(parts) == 6:
        tag = re.fullmatch(r"(\d+)(.*)", parts[2])
        if not tag:
            return None
        build = (int(tag.group(1)), tag.group(2))
    return min(matches), build


def select_archive(files, ranks):
    """Pick the archive pip would install: best wheel, falling back to the source archive."""
    candidates = [item for item in files
                  if not item.get("yanked") and python_supported(item.get("requires_python"))]
    wheels = [(wheel_rank(item["filename"], ranks), item) for item in candidates
              if item["filename"].endswith(".whl")]
    wheels = [(key, item) for key, item in wheels if key is not None]
    if wheels:
        # pip prefers the most specific tag, then the highest build tag.
        best = min(key[0] for key, _ in wheels)
        return max((pair for pair in wheels if pair[0][0] == best), key=lambda pair: pair[0][1])[1]
    for suffix in (".tar.gz", ".zip"):
        sources = [item for item in candidates if item["packagetype"] == "sdist" and item["filename"].endswith(suffix)]
        if sources:
            return sources[0]
    return None


def release_files(name, version):
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    for attempt in range(3):
        try:
            with open_https(url, "pypi.org", timeout=60, headers={"Accept": "application/json"}) as response:
                return json.load(response)["urls"]
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def refresh(lock, constraints, fetch=release_files):
    pins = {}
    for line in constraints.read_text().splitlines():
        if "==" in line:
            name, version = line.split("==", 1)
            pins[normalize(name)] = (name, version)
    for pin in pypi.TRANSIENT_PINS:
        name, version = pin.split("==", 1)
        pins.setdefault(normalize(name), (name, version))

    ranks = supported_tags()
    entries = []
    changes = []
    for line in lock.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        requirement, _, _ = line.split()
        name, _ = requirement.split("==", 1)
        pinned = pins.get(normalize(name))
        if pinned is None:
            changes.append(f"removed {requirement}: no longer pinned in {constraints}")
            continue
        pinned_requirement = "==".join(pinned)
        if pinned_requirement == requirement:
            entries.append(line)
            continue
        archive = select_archive(fetch(*pinned), ranks)
        if archive is None:
            raise ValueError(f"no PyPI archive for {pinned_requirement} is installable on the VS host")
        entries.append(f"{pinned_requirement} {archive['digests']['sha256']} {archive['url']}")
        changes.append(f"updated {requirement} -> {pinned_requirement} ({archive['filename']})")

    text = HEADER + "".join(f"{entry}\n" for entry in entries)
    if text != lock.read_text():
        lock.write_text(text)
    # Validate the refreshed lock with the same rules the VS host installer uses.
    list(pypi.archives(lock, constraints))
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=pypi.LOCK)
    parser.add_argument("--constraints", type=Path, default=pypi.CONSTRAINTS)
    args = parser.parse_args()
    for change in refresh(args.lock, args.constraints):
        print(change)


if __name__ == "__main__":
    main()
