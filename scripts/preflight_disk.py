#!/usr/bin/env python3
"""Pre-flight disk space check for a SONiC build.

A SONiC build writes to several unrelated places: the repo checkout (git
submodules, ``target/``, the rootfs and the nested dockerd store), the host
Docker/containerd image store, and the optional artifact caches. Those places
often live on different partitions, and running out of space in any of them
fails the build late (the slave image fails at the export step after ~70
steps, for example).

This script resolves each location, finds the partition it lives on, adds up
the space each item still needs on that partition, and compares the total with
what is free. Anything that is already present (initialised submodules, the
slave image, files already in ``target/`` or in a cache) is not counted again.

The sizes of things that do not exist yet are estimates. They live in
ESTIMATES_GB / SUBMODULE_GITDIR_MB below and can be overridden with
``SONIC_PREFLIGHT_EST_<KEY>_GB`` environment variables.

Standard library only; run it with ``python3 -I``.
"""

import argparse
import json
import os
import re
import subprocess
import sys

GB = 1024 ** 3
MB = 1024 ** 2

# Rough space the build needs when starting from nothing, per item. Calibrated
# so the total lands near the "100G for one platform" in the README.
ESTIMATES_GB = {
    "SLAVE_IMAGE": 20,    # sonic-slave image plus the transient copy made while exporting it
    "NESTED_DOCKER": 40,  # dockerd store inside the slave; wiped at the start of every run
    "ROOTFS": 6,          # fsroot-<platform>; rebuilt every run
    "TARGET": 20,         # target/: debs, wheels, docker-*.gz, the installer
    "DPKG_CACHE": 10,     # SONIC_DPKG_CACHE_SOURCE, only when SONIC_DPKG_CACHE_METHOD != none
    "VERSION_CACHE": 5,   # SONIC_VERSION_CACHE_SOURCE, only when SONIC_VERSION_CACHE_METHOD != none
    "BAZEL_CACHE": 8,     # SONIC_BAZEL_CACHE_SOURCE, only when set
}

# Size of the git directory for submodules that are bigger than the default,
# measured from a full checkout. A submodule needs roughly this twice: once
# for the history and once for the working tree.
SUBMODULE_GITDIR_MB = {
    "src/sonic-frr/frr": 232,
    "platform/p4/SAI-P4-BM": 161,
    "src/sonic-sairedis": 100,
    "platform/alpinevs": 95,
    "src/scapy": 91,
    "platform/mellanox/hw-management/hw-mgmt": 48,
}
SUBMODULE_GITDIR_DEFAULT_MB = 15

HINT_REPO = "build from a checkout on a larger partition"
SAFETY_MARGIN = 0.10
CACHING_METHODS = ("cache", "rcache", "wcache", "rwcache")


def estimate(key):
    env = os.environ.get("SONIC_PREFLIGHT_EST_%s_GB" % key)
    gb = float(env) if env else ESTIMATES_GB[key]
    return int(gb * GB)


# ---------------------------------------------------------------- filesystem

def nearest_existing(path):
    path = os.path.abspath(path)
    while not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return path


def device_of(path):
    return os.stat(nearest_existing(path)).st_dev


def free_bytes(path):
    st = os.statvfs(nearest_existing(path))
    return st.f_bavail * st.f_frsize


def mount_point(path):
    """Return the mount point of the filesystem containing path."""
    path = os.path.realpath(nearest_existing(path))
    while not os.path.ismount(path):
        path = os.path.dirname(path)
    return path


def dir_size(path, exclude=()):
    """Allocated bytes under path, or 0 if it does not exist.

    du exits non-zero when it meets unreadable directories (root-owned build
    output) but still prints a total for what it could read, so the exit code
    is ignored.
    """
    # Resolve symlinks first: du given a symlink measures the link, not its target.
    path = os.path.realpath(path)
    exclude = [os.path.realpath(e) for e in exclude]
    if not os.path.isdir(path):
        return 0
    cmd = ["du", "-sk", "-x"] + ["--exclude=%s" % e for e in exclude] + [path]
    out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         universal_newlines=True).stdout
    try:
        return int(out.split()[0]) * 1024
    except (IndexError, ValueError):
        return 0


def is_inside(child, parent):
    child, parent = os.path.realpath(child), os.path.realpath(parent)
    return child != parent and child.startswith(parent.rstrip("/") + "/")


# -------------------------------------------------------------------- docker

def run(cmd):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
    if r.returncode != 0:
        return None, r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "exit %d" % r.returncode
    return r.stdout, None


CONTAINERD_DEFAULT_ROOT = "/var/lib/containerd"


def parse_containerd_root(cfg):
    """Return the top-level root = '...' from `containerd config dump`, or None.

    containerd 2.x prints single-quoted TOML strings, older versions double-quoted.
    """
    m = re.search(r'^root\s*=\s*(["\'])(.*?)\1', cfg or "", re.M)
    return m.group(2) if m else None


def docker_image_store():
    """Return (path, description, error) for where host docker keeps images.

    With the containerd image store, image layers live under the containerd
    root rather than the Docker data-root, and the two are often on different
    partitions.
    """
    out, err = run(["docker", "info", "--format", "{{json .}}"])
    if out is None:
        return None, None, "docker unreachable: %s" % err
    try:
        info = json.loads(out)
        root = info.get("DockerRootDir") or "/var/lib/docker"
        drivers = dict(info.get("DriverStatus") or [])
    except (ValueError, TypeError, AttributeError):
        return None, None, "docker info returned output that could not be understood"
    if "containerd" in drivers.get("driver-type", ""):
        found = parse_containerd_root(run(["containerd", "config", "dump"])[0])
        if found:
            return found, "containerd root", None
        return (CONTAINERD_DEFAULT_ROOT,
                "containerd root, ASSUMED default: 'containerd config dump' gave no root", None)
    return root, "docker data-root", None


def docker_image_present(ref):
    out, _ = run(["docker", "image", "inspect", "--format", "{{.Id}}", ref])
    return out is not None


# ---------------------------------------------------------------- submodules

# Children of a submodule that is not checked out cannot be listed until the
# parent has been cloned, so a flat allowance stands in for them (the SONiC tree
# has 8 nested submodules under 51 top-level ones; measured on a full checkout
# they total about 490 MB, history plus working tree).
NESTED_ALLOWANCE_MB = 500


def parse_gitmodules(text):
    """Return [(name, path)] for every submodule in .gitmodules text."""
    entries, name, path = [], None, None
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r'\[submodule\s+"(.*)"\]$', line)
        if m:
            if name is not None and path:
                entries.append((name, path))
            name, path = m.group(1), None
            continue
        m = re.match(r'path\s*=\s*(.*)$', line)
        if m and name is not None:
            path = m.group(1).strip().strip('"')
    if name is not None and path:
        entries.append((name, path))
    return entries


def read_text(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def gitdir_of(worktree):
    """The git directory of a checked-out submodule: its .git is a file saying where."""
    dot_git = os.path.join(worktree, ".git")
    if os.path.isdir(dot_git):
        return dot_git
    m = re.match(r"gitdir:\s*(.*)", read_text(dot_git).strip())
    return os.path.normpath(os.path.join(worktree, m.group(1))) if m else None


def walk_submodules(workdir, modules_root, prefix, rows):
    """Append (path, size_fresh, size_now) rows. Return True if some children were not visible.

    A nested submodule's git directory lives inside its parent's, as
    <parent gitdir>/modules/<name> (keyed by submodule name, not by path).
    """
    unseen = False
    for name, path in parse_gitmodules(read_text(os.path.join(workdir, ".gitmodules"))):
        rel = prefix + path
        full = SUBMODULE_GITDIR_MB.get(rel, SUBMODULE_GITDIR_DEFAULT_MB) * MB
        work = os.path.join(workdir, path)
        has_worktree = os.path.exists(os.path.join(work, ".git"))
        has_gitdir = os.path.isdir(os.path.join(modules_root, name))
        if has_worktree:
            now = 0
        elif has_gitdir:
            now = full          # history is cached, only the checkout is missing
        else:
            now = 2 * full
        rows.append((rel, 2 * full, now))
        gitdir = gitdir_of(work) if has_worktree else None
        if gitdir:
            unseen |= walk_submodules(work, os.path.join(gitdir, "modules"), rel + "/", rows)
        else:
            unseen = True
    return unseen


def submodule_state(repo):
    """Return ([(path, size_fresh, size_now)], children_not_visible)."""
    out, _ = run(["git", "-C", repo, "rev-parse", "--git-common-dir"])
    common = os.path.join(repo, (out or ".git").strip())
    rows = []
    unseen = walk_submodules(repo, os.path.join(common, "modules"), "", rows)
    return rows, unseen


# --------------------------------------------------------------------- items

class Item:
    def __init__(self, name, path, fresh, now, note="", hint=""):
        self.name, self.path, self.fresh, self.now, self.note, self.hint = name, path, fresh, now, note, hint


def build_items(a):
    items, warnings = [], []
    repo = os.path.abspath(a.repo)

    subs, unseen = submodule_state(repo)
    missing = [p for p, _, now in subs if now]
    fresh = sum(f for _, f, _ in subs)
    now = sum(n for _, _, n in subs)
    note = "%d of %d to fetch" % (len(missing), len(subs))
    if unseen:
        fresh, now = fresh + NESTED_ALLOWANCE_MB * MB, now + NESTED_ALLOWANCE_MB * MB
        note += ", plus an allowance for nested ones"
    items.append(Item("git submodules", repo, fresh, now, note, HINT_REPO))

    store, what, err = docker_image_store()
    if err:
        warnings.append("slave image not checked: " + err)
    else:
        present = a.slave_image and docker_image_present(a.slave_image)
        items.append(Item("slave image", store, estimate("SLAVE_IMAGE"), 0 if present else estimate("SLAVE_IMAGE"),
                          "%s, %s" % (what, "already built" if present else "will be built"),
                          "move the docker data-root (or the containerd root) to a larger partition"))

    if a.nested_in_image_store:
        # Without the overlay driver the build's dockerd keeps its images inside
        # the slave container's own layer, i.e. in the host image store.
        if store:
            items.append(Item("nested dockerd store", store, estimate("NESTED_DOCKER"), estimate("NESTED_DOCKER"),
                              "inside the slave container (not overlay): host image store, no credit",
                              "move the docker data-root (or the containerd root) to a larger partition"))
        else:
            warnings.append("nested dockerd store not checked: host image store unknown")
    else:
        items.append(Item("nested dockerd store", a.docker_root, estimate("NESTED_DOCKER"), estimate("NESTED_DOCKER"),
                          "wiped each run, no credit", HINT_REPO))
    rootfs = os.path.join(repo, "fsroot-%s" % a.platform if a.platform else "fsroot")
    items.append(Item("image rootfs", rootfs, estimate("ROOTFS"), estimate("ROOTFS"), "rebuilt each run, no credit", HINT_REPO))

    target = os.path.join(repo, a.target_path)
    have = dir_size(target)
    items.append(Item("output (target/)", target, estimate("TARGET"), max(0, estimate("TARGET") - have),
                      "%.1f GiB already present" % (have / GB), HINT_REPO))

    caches = []
    if a.dpkg_cache_method in CACHING_METHODS and a.dpkg_cache:
        caches.append(("dpkg cache", a.dpkg_cache, "DPKG_CACHE", "SONIC_DPKG_CACHE_SOURCE"))
    if a.version_cache_method in CACHING_METHODS and a.version_cache:
        caches.append(("version cache", a.version_cache, "VERSION_CACHE", "SONIC_VERSION_CACHE_SOURCE"))
    if a.bazel_cache:
        caches.append(("bazel cache", a.bazel_cache, "BAZEL_CACHE", "SONIC_BAZEL_CACHE_SOURCE"))
    for name, path, key, var in caches:
        # The version and bazel caches default to subdirectories of the dpkg
        # cache; keep their contents out of the parent so nothing is credited twice.
        nested = [c[1] for c in caches if is_inside(c[1], path)]
        have = dir_size(path, exclude=nested)
        items.append(Item(name, path, estimate(key), max(0, estimate(key) - have),
                          "%.1f GiB already present" % (have / GB),
                          "set %s in rules/config.user to a larger partition" % var))
    return items, warnings


# --------------------------------------------------------------- accounting

def accumulate(items):
    """Group items by partition: {dev: {"mount", "free", "fresh", "now", "items"}}."""
    parts = {}
    for it in items:
        dev = device_of(it.path)
        p = parts.setdefault(dev, {"mount": mount_point(it.path), "free": free_bytes(it.path),
                                   "fresh": 0, "now": 0, "items": []})
        p["fresh"] += it.fresh
        p["now"] += it.now
        p["items"].append(it)
    return parts


def fmt(n):
    return "%.1f" % (n / GB) if n else "-"


def report(items, parts, warnings):
    w = max(len(i.name) for i in items)
    wp = max(len(i.path) for i in items)
    print("%-*s  %-*s  %-12s %9s %9s  %s" % (w, "Item", wp, "Location", "Partition", "Fresh GiB", "Need GiB", "Note"))
    for dev, p in sorted(parts.items(), key=lambda kv: kv[1]["mount"]):
        for it in p["items"]:
            print("%-*s  %-*s  %-12s %9s %9s  %s" % (w, it.name, wp, it.path, p["mount"], fmt(it.fresh), fmt(it.now), it.note))
    print()
    print("%-12s %10s %10s %10s %10s  %s" % ("Partition", "Free GiB", "Fresh GiB", "Need GiB", "+10% GiB", "Verdict"))
    ok = True
    for dev, p in sorted(parts.items(), key=lambda kv: kv[1]["mount"]):
        required = int(p["now"] * (1 + SAFETY_MARGIN))
        short = required - p["free"]
        verdict = "ok" if short <= 0 else "SHORT by %.1f GiB" % (short / GB)
        ok = ok and short <= 0
        print("%-12s %10s %10s %10s %10s  %s" % (p["mount"], fmt(p["free"]), fmt(p["fresh"]), fmt(p["now"]),
                                                 fmt(required), verdict))
    print("\nFresh = what a clean host needs. Need = what this host still needs, given what is already present.")
    for msg in warnings:
        print("warning: " + msg)
    if not ok:
        explain_shortfall(parts)
    return ok


def explain_shortfall(parts):
    print("\nNot enough free space. The build would likely fail partway through with 'No space left on device'.")
    for p in sorted(parts.values(), key=lambda p: p["mount"]):
        if int(p["now"] * (1 + SAFETY_MARGIN)) <= p["free"]:
            continue
        print("\n%s needs room for:" % p["mount"])
        for it in sorted(p["items"], key=lambda i: -i.now):
            if it.now:
                print("  %6s GiB  %-22s %s" % (fmt(it.now), it.name, it.hint))
    print("\nFree space on that partition, or point the items above somewhere larger.")
    print("To run the build anyway:  SONIC_SKIP_PREFLIGHT=y make ...   (skip all pre-build checks)")
    print("                          SONIC_PREFLIGHT_WARN_ONLY=y make ...   (report, but do not stop)")


def main(argv=None):
    env = os.environ.get
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=os.getcwd())
    ap.add_argument("--platform", default=env("PLATFORM", ""))
    ap.add_argument("--target-path", default="target")
    ap.add_argument("--docker-root", required=True,
                    help="nested dockerd store: fsroot.docker.<bldenv>, or the multiarch data root")
    ap.add_argument("--nested-in-image-store", action="store_true",
                    help="the nested dockerd store is not bind-mounted, so it lives in the host image store")
    ap.add_argument("--slave-image", default="", help="image:tag of the slave image")
    ap.add_argument("--dpkg-cache", default=env("SONIC_DPKG_CACHE_SOURCE", "/var/cache/sonic/artifacts"))
    ap.add_argument("--dpkg-cache-method", default=env("SONIC_DPKG_CACHE_METHOD", "none"))
    ap.add_argument("--version-cache", default=env("SONIC_VERSION_CACHE_SOURCE", ""))
    ap.add_argument("--version-cache-method", default=env("SONIC_VERSION_CACHE_METHOD", "none"))
    ap.add_argument("--bazel-cache", default=env("SONIC_BAZEL_CACHE_SOURCE", ""))
    ap.add_argument("--warn-only", action="store_true", help="report a shortfall but exit 0")
    a = ap.parse_args(argv)

    items, warnings = build_items(a)
    ok = report(items, accumulate(items), warnings)
    return 0 if ok or a.warn_only else 1


if __name__ == "__main__":
    sys.exit(main())
