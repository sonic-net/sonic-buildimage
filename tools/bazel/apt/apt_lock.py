#!/usr/bin/env python3
"""Keep Bazel's APT lock on Make's Debian snapshot.

update: set sources.json to files/build/versions-public/default/versions-mirror,
        take the package requests from sonic-build-infra, move their exact pins to
        the snapshot's newest versions, and regenerate apt.lock.json with
        sonic-build-infra's apt/lock.py (resolved without the previous lock's
        version preferences, so every package takes the snapshot's newest version).
        It also sets MODULE.bazel's debian_trixie base image to Make's
        debian:trixie digest in versions-docker: the image keeps its base
        packages, so the lock's exact dependencies (perl on perl-base) must match it.
check:  fail when sources.json differs from versions-mirror, the debian_trixie
        digest differs from versions-docker, or a Make image pins a package the
        lock carries at another version. Packages SONiC builds itself (a version
        with "+fips" or "sonic") and OWN_BUILDS are exempt. It warns, without
        failing, when the slave's TOOLCHAIN records differ from sonic-build-infra's
        lock, which Bazel compiles against.
"""

import argparse
import functools
import json
import lzma
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
HERE = ROOT / "tools/bazel/apt"
MIRROR = ROOT / "files/build/versions-public/default/versions-mirror"
VERSIONS = ROOT / "files/build/versions-public"
DOCKER = VERSIONS / "default/versions-docker"
MODULE = ROOT / "MODULE.bazel"
BASE_PULL = re.compile(r'(name = "debian_trixie",\n    digest = ")(sha256:[0-9a-f]{64})(")')
SNAPSHOT = "https://snapshot.debian.org/archive/"
# Packages Make builds or takes from a vendor whose version has no "+fips" or
# "sonic" mark: package name -> where Make gets it.
OWN_BUILDS = {
    "bash": "src/bash",
    "libsensors5": "src/lm-sensors",
    "libteam-dev": "src/libteam",
    "libteam5": "src/libteam",
    "libteamdctl0": "src/libteam",
    "ibverbs-providers": "NVIDIA BlueField SDK rdma-core",
    "libibverbs-dev": "NVIDIA BlueField SDK rdma-core",
    "libibverbs1": "NVIDIA BlueField SDK rdma-core",
}
SLAVE = "dockers/sonic-slave-trixie"
# Build-only packages: Make compiles against the slave's, Bazel against sonic-build-infra's lock.
TOOLCHAIN = ("binutils", "gcc-14", "libc6-dev", "libssl-dev", "libstdc++-14-dev", "linux-libc-dev", "zlib1g-dev")


def read_json(path):
    return json.loads(Path(path).read_text())


def write_json(path, document):
    Path(path).write_text(json.dumps(document, indent=2) + "\n")


def mirror():
    return dict(line.split("==", 1) for line in MIRROR.read_text().split() if line.startswith("debian"))


def snapshot_sources(document, stamps):
    """Return the source document with each snapshot URI on Make's timestamp."""
    for source in document["sources"]:
        source["uris"] = [re.sub(r"archive/(debian|debian-security)/[0-9]{8}T[0-9]{6}Z",
                                 lambda m: "archive/" + m[1] + "/" + stamps[m[1]], uri) for uri in source["uris"]]
    return document


# Debian version ordering (deb-version(7)).
def _order(c):
    return -1 if c == "~" else 0 if c.isdigit() else ord(c) if c.isalpha() else ord(c) + 256


def _part(a, b):
    while a or b:
        na, nb = re.match(r"[^0-9]*", a)[0], re.match(r"[^0-9]*", b)[0]
        a, b = a[len(na):], b[len(nb):]
        for i in range(max(len(na), len(nb))):
            ca = _order(na[i]) if i < len(na) else 0
            cb = _order(nb[i]) if i < len(nb) else 0
            if ca != cb:
                return ca - cb
        da, db = re.match(r"[0-9]*", a)[0], re.match(r"[0-9]*", b)[0]
        a, b = a[len(da):], b[len(db):]
        if int(da or 0) != int(db or 0):
            return int(da or 0) - int(db or 0)
    return 0


def vcmp(a, b):
    def split(v):
        epoch, rest = v.split(":", 1) if ":" in v else ("0", v)
        upstream, _, revision = rest.rpartition("-") if "-" in rest else (rest, "", "0")
        return int(epoch), upstream, revision
    (ea, ua, ra), (eb, ub, rb) = split(a), split(b)
    return (ea - eb) or _part(ua, ub) or _part(ra, rb)


def index(sources, cache):
    """{(suite, arch): {name: {versions}}} for every snapshot source."""
    result = {}
    for source in sources["sources"]:
        if source.get("origin"):
            continue
        for uri in source["uris"]:
            for suite in source["suites"]:
                for arch in source["architectures"]:
                    names = result.setdefault((suite, arch), {})
                    for component in source["components"]:
                        url = f"{uri}/dists/{suite}/{component}/binary-{arch}/Packages.xz"
                        path = cache / re.sub(r"[^A-Za-z0-9._-]", "_", url)
                        if not path.exists():
                            with urllib.request.urlopen(url, timeout=300) as response:
                                path.write_bytes(response.read())
                        for stanza in lzma.decompress(path.read_bytes()).decode("utf-8", "replace").split("\n\n"):
                            name = re.search(r"^Package: (\S+)", stanza, re.M)
                            version = re.search(r"^Version: (\S+)", stanza, re.M)
                            if name and version:
                                names.setdefault(name[1], set()).add(version[1])
    return result


BINNMU = re.compile(r"\+b[0-9]+$")
PIN = re.compile(r"^([^:\s]+)(?::(\S+))?\s*\(= ([^)]+)\)(?:\s*\[(\S+)\])?$")


def move_pins(requests, available):
    """Move every exact Debian request to the newest version in its set's suites."""
    moved = 0
    for name, request in requests["dependency_sets"].items():
        suites = request.get("suites") or sorted({suite for suite, _ in available})
        for i, package in enumerate(request["packages"]):
            match = PIN.match(package)
            if not match or "~debian." in match[3]:
                continue
            arch = match[2] or match[4] or "amd64"
            arch = "amd64" if arch == "all" else arch
            versions = set().union(*[available.get((suite, arch), {}).get(match[1], set()) for suite in suites])
            if not versions:
                raise SystemExit(f"{name}: {match[1]}:{arch} is not in the snapshot")
            newest = max(versions, key=functools.cmp_to_key(vcmp))
            if newest != match[3]:
                request["packages"][i] = package.replace(f"(= {match[3]})", f"(= {newest})")
                moved += 1
    return moved


def reachable(lock):
    packages, seen = lock["packages"], set()
    pending = [key + "=" + version for group in lock["dependency_sets"].values()
               for roots in group["sets"].values() for key, version in roots.items()]
    while pending:
        key = pending.pop()
        if key not in seen and key in packages:
            seen.add(key)
            pending.extend(packages[key]["depends_on"])
    return seen


def move_fixed(requests, lock):
    """Move pinned_packages to the identity of the same name the new lock reaches."""
    packages, keys = lock["packages"], reachable(lock)
    for pin in requests.get("pinned_packages", []):
        fields = ("suite", "name", "architecture", "version")
        if any(all(packages[key][f] == pin[f] for f in fields) for key in keys):
            continue
        family = pin["suite"].split("-")[0]
        found = {(packages[k]["suite"], packages[k]["version"], packages[k]["sha256"]) for k in keys
                 if packages[k]["name"] == pin["name"] and packages[k]["architecture"] == pin["architecture"]
                 and packages[k]["suite"].split("-")[0] == family}
        if len(found) != 1:
            raise SystemExit(f"pinned {pin['name']}:{pin['architecture']} has {len(found)} candidates")
        pin["suite"], pin["version"], pin["sha256"] = found.pop()


def infra_file(name):
    """A file of the sonic-build-infra module this workspace pins."""
    base = subprocess.run(["bazel", "info", "output_base"], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout.strip()
    subprocess.run(["bazel", "fetch", "@sonic_build_infra//apt:all"], cwd=ROOT, check=True)
    return Path(base, "external", "sonic-build-infra+", "apt", name)


def make_base():
    """Make's debian:trixie digest."""
    digests = {line.split("==", 1)[1] for line in DOCKER.read_text().split()
               if line.split("==", 1)[0].split(":", 1)[-1] == "debian:trixie"}
    if len(digests) != 1:
        sys.exit(f"{DOCKER}: expected one debian:trixie digest, found {sorted(digests)}")
    return digests.pop()


def update(args):
    module = MODULE.read_text()
    MODULE.write_text(BASE_PULL.sub(lambda match: match[1] + make_base() + match[3], module, count=1))
    lock_py = args.lock_py or infra_file("lock.py")
    infra_requests = args.requests or infra_file("requests.json")
    sources = snapshot_sources(read_json(HERE / "sources.json"), mirror())
    write_json(HERE / "sources.json", sources)
    work = Path(args.work_dir or tempfile.mkdtemp(prefix="apt-lock-"))
    (work / "index").mkdir(parents=True, exist_ok=True)
    requests = read_json(infra_requests)
    print("moved exact requests:", move_pins(requests, index(sources, work / "index")))
    write_json(work / "requests.json", {key: value for key, value in requests.items() if key != "pinned_packages"})
    common = [sys.executable, str(lock_py), "update", "--sources", str(HERE / "sources.json"),
              "--allow-source-change", "--allow-version-change", "--bazel", args.bazel]
    common += ["--bazel-startup-option=" + option for option in args.bazel_startup_option]
    common += ["--bazel-option=" + option for option in args.bazel_option]
    # The resolver prefers the previous lock's versions: resolve with none.
    fresh = work / "apt.lock.json"
    fresh.unlink(missing_ok=True)
    subprocess.run(common + ["--requests", str(work / "requests.json"), "--lock", str(fresh),
                             "--work-dir", str(work / "fresh")], check=True)
    move_fixed(requests, read_json(fresh))
    write_json(HERE / "requests.json", requests)
    shutil.copy(fresh, HERE / "apt.lock.json")
    subprocess.run(common + ["--requests", str(HERE / "requests.json"), "--lock", str(HERE / "apt.lock.json"),
                             "--work-dir", str(work / "final")], check=True)


def make_pins():
    """{(image directory, family, arch): {name: (version, from versions-deb-<dist>)}}.

    Make applies versions-deb-<dist> to every architecture and
    versions-deb-<dist>-<arch> over it (scripts/versions_manager.py).
    """
    files = []
    for path in VERSIONS.glob("**/versions-deb-*"):
        match = re.fullmatch(r"versions-deb-(trixie|bookworm)(?:-(amd64|arm64|armhf))?", path.name)
        if match:
            pins = dict(line.split("==", 1) for line in path.read_text().split() if "==" in line)
            files.append((str(path.parent.relative_to(VERSIONS)), match[1], match[2] or "", pins))
    result = {}
    for image, family, arch, pins in sorted(files, key=lambda item: item[:3]):
        for each in [arch] if arch else ["amd64", "arm64", "armhf"]:
            result.setdefault((image, family, each), {}).update(
                {name: (version, not arch) for name, version in pins.items()})
    return result


def lock_versions(path):
    """{(family, arch, name): {versions}} of an APT lock."""
    locked = {}
    for record in read_json(path)["packages"].values():
        family = record["suite"].split("-")[0]
        archs = ("amd64", "arm64", "armhf") if record["architecture"] == "all" else (record["architecture"],)
        for arch in archs:
            locked.setdefault((family, arch, record["name"]), set()).add(record["version"])
    return locked


def check(args):
    failures = []
    stamps = mirror()
    for source in read_json(HERE / "sources.json")["sources"]:
        for uri in source["uris"]:
            match = re.search(r"archive/(debian|debian-security)/([0-9]{8}T[0-9]{6}Z)", uri)
            if match and match[2] != stamps.get(match[1]):
                failures.append(f"snapshot {uri} is not versions-mirror's {match[1]}=={stamps.get(match[1])}")
    base = BASE_PULL.search(MODULE.read_text())
    if not base or base[2] != make_base():
        failures.append(f"debian_trixie {base and base[2]} is not versions-docker's debian:trixie {make_base()}")
    locked = lock_versions(HERE / "apt.lock.json")
    exempt = rebuilds = 0
    pins_by_image = make_pins()
    for (image, family, arch), pins in pins_by_image.items():
        for name, (version, dist_wide) in sorted(pins.items()):
            bazel = locked.get((family, arch, name))
            if not bazel or version in bazel:
                continue
            if "+fips" in version or "sonic" in version or name in OWN_BUILDS:
                exempt += 1
                continue
            # versions-deb-<dist> names the AMD64 build; Debian rebuilds a package
            # per architecture (binNMU, +bN), so another architecture installs its own.
            if dist_wide and arch != "amd64" and BINNMU.sub("", version) in {BINNMU.sub("", v) for v in bazel}:
                rebuilds += 1
                continue
            failures.append(f"{image} {family}/{arch} {name}: Make {version}, Bazel {', '.join(sorted(bazel))}")
    if args.lock_py:
        toolchain = lock_versions(args.lock_py.parent / "apt.lock.json")
        for arch in ("amd64", "arm64", "armhf"):
            for name in TOOLCHAIN:
                version, _ = pins_by_image.get((SLAVE, "trixie", arch), {}).get(name, (None, None))
                infra = toolchain.get(("trixie", arch, name))
                if version and infra and version not in infra:
                    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") else "WARN "
                    print(f"{prefix}toolchain {arch} {name}: slave {version}, sonic-build-infra lock "
                          f"{', '.join(sorted(infra))}")
        subprocess.run([sys.executable, str(args.lock_py), "check", "--sources", str(HERE / "sources.json"),
                        "--requests", str(HERE / "requests.json"), "--lock", str(HERE / "apt.lock.json")], check=True)
    for failure in failures:
        print("FAIL", failure)
    print(f"{len(failures)} differences, {exempt} exempt SONiC or vendor builds, "
          f"{rebuilds} other-architecture rebuilds of Make's AMD64 pin")
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("operation", choices=["update", "check"])
    parser.add_argument("--lock-py", type=Path, help="sonic-build-infra apt/lock.py (default: the pinned module's)")
    parser.add_argument("--requests", type=Path, help="sonic-build-infra apt/requests.json (default: the pinned module's)")
    parser.add_argument("--bazel", default="bazel")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--bazel-startup-option", action="append", default=[])
    parser.add_argument("--bazel-option", action="append", default=[])
    args = parser.parse_args()
    return update(args) if args.operation == "update" else check(args)


if __name__ == "__main__":
    sys.exit(main())
