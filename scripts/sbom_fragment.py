#!/usr/bin/env python3
"""
sbom_fragment.py — emit a CycloneDX 1.6 fragment for a single build artifact.

Invoked from slave.mk recipes after each artifact is built. Reads context
from environment variables:

    ARTIFACT      Required. Path to the just-built .deb / .whl / .gz.
    RECIPE_TYPE   Required. One of:
                  DPKG_DEB, MAKE_DEB, DERIVED_DEB, EXTRA_DEB,
                  ONLINE_DEB, COPY_DEB, PYTHON_STDEB, PYTHON_WHEEL,
                  DOCKER_IMAGE.
    SRC_PATH      Optional. Value of $($*_SRC_PATH). Used for submodule
                  + patch detection.
    URL           Optional. Value of $($*_URL) for ONLINE_DEB recipes.
    DEPENDS       Optional. Build dependencies.
    RDEPENDS      Optional. Runtime dependencies.
    MAIN_DEB      Optional. For DERIVED_DEB / EXTRA_DEB: filename of the
                  parent .deb that produced this artifact.

Output: <ARTIFACT>.cdx.json next to the artifact.

What this script emits per fragment:
    - Recipe-driven identity: PURL, name, version, arch from the
      artifact filename and recipe context.
    - Source provenance: git submodule URL + commit SHA when SRC_PATH
      is a submodule or a directory inside one.
    - Source repository: a pkg:github/<owner>/<repo>@<commit> component
      for each submodule the artifact was built from, where the
      artifact's own PURL does not already name it.
    - Patch enumeration: SHA-256 per patch file, over every directory
      sbom_cve_refs.patch_dirs() finds for SRC_PATH — the same set the
      VEX extractor reads, so the two cannot disagree about which
      patches the build applies.
    - Aggregate patch-set SHA-1 over (series + *.patch), matching the
      scheme used internally by src/sonic-frr/Makefile.
    - Upstream ancestor (pedigree.ancestors[]) when detectable:
      - dget upstream resolved from versions-web for apt-source recipes
      - nested-submodule ancestor for sonic-net wrappers around upstream
      - direct submodule ancestor for non-sonic-net submodules
    - Vendor supplier identity for SONIC_ONLINE_DEBS, derived from URL
      pattern, and the license the .deb carries. ARTIFACT_LICENSE
      env-var override wins when set.

License resolution for apt-installed packages is
performed later by the aggregator (build_sbom.py) against
copyrights.tar.gz tarballs harvested by the build hook; it is not
done here.

Exits 1 when ARTIFACT or RECIPE_TYPE is unset or the fragment cannot be
built or written, and 0 otherwise (including a missing artifact). slave.mk
appends `|| true` unless SBOM_STRICT=y.
"""

import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any, Optional

# Invoked from make with an arbitrary working directory, so locate the
# sibling module relative to this file rather than relying on cwd.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sbom_cve_refs  # noqa: E402  (needs the path set above)
import sbom_os_release  # noqa: E402  (needs the path set above)
import sbom_purl  # noqa: E402  (needs the path set above)
import sbom_resolve_licenses  # noqa: E402  (needs the path set above)


def warn(msg: str) -> None:
    sys.stderr.write(f"[sbom_fragment.py] WARNING: {msg}\n")


def info(msg: str) -> None:
    # Silent by default: per-artifact emission would log ~120 lines per build.
    # Set SBOM_DEBUG=y in the env to see normal progress messages.
    if os.environ.get("SBOM_DEBUG", "n") == "y":
        sys.stderr.write(f"[sbom_fragment.py] {msg}\n")


# ----------------------------------------------------------------------------
# Filename parsers
# ----------------------------------------------------------------------------

_DEB_RE = re.compile(r"^(?P<name>[^_]+)_(?P<version>[^_]+)_(?P<arch>[^.]+)\.deb$")
_WHL_RE = re.compile(
    r"^(?P<name>[^-]+)-(?P<version>[^-]+)-"
    r"(?P<pytag>[^-]+)-(?P<abitag>[^-]+)-(?P<plat>[^.]+)\.whl$"
)
_GZ_RE = re.compile(r"^(?P<name>.+?)(?P<dbg>-dbg)?\.gz$")


def _deb_control(path: str) -> Optional[dict]:
    """Name, version (no epoch, like a filename's), arch and source package
    from a .deb's control fields, for a filename that is not
    ``<name>_<version>_<arch>``
    (``libsaibcm_dnx_15.2.1.0.0.0.11.3_amd64.deb`` is libsaibcm)."""
    try:
        out = subprocess.run(
            ["dpkg-deb", "-f", path, "Package", "Source", "Version",
             "Architecture"],
            capture_output=True, text=True, check=True, timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    fields = {}
    for line in out.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    if not fields.get("Package") or not fields.get("Version"):
        return None
    return {"name": fields["Package"],
            "source": (fields.get("Source") or fields["Package"]).split()[0],
            "version": re.sub(r"^\d+:", "", fields["Version"]),
            "arch": fields.get("Architecture", "")}


def parse_artifact_name(path: str) -> dict:
    """Best-effort decompose an artifact filename."""
    fn = os.path.basename(path)
    if fn.endswith(".deb"):
        m = _DEB_RE.match(fn)
        if m:
            return {
                "kind": "deb",
                "name": m.group("name"),
                "version": m.group("version"),
                "arch": m.group("arch"),
                "filename": fn,
            }
        control = _deb_control(path)
        if control:
            return {"kind": "deb", **control, "filename": fn}
    if fn.endswith(".whl"):
        m = _WHL_RE.match(fn)
        if m:
            return {
                "kind": "wheel",
                "name": m.group("name").replace("_", "-").lower(),
                "version": m.group("version"),
                "arch": "any",
                "py_tag": m.group("pytag"),
                "abi_tag": m.group("abitag"),
                "platform_tag": m.group("plat"),
                "filename": fn,
            }
    if fn.endswith(".gz"):
        m = _GZ_RE.match(fn)
        if m:
            return {
                "kind": "docker",
                "name": m.group("name"),
                "version": os.environ.get("SONIC_IMAGE_VERSION", "0.0.0"),
                "arch": os.environ.get("CONFIGURED_ARCH", "amd64"),
                "filename": fn,
                "debug": bool(m.group("dbg")),
            }
    return {
        "kind": "unknown",
        "name": fn,
        "version": "0.0.0",
        "arch": os.environ.get("CONFIGURED_ARCH", "amd64"),
        "filename": fn,
    }


# ----------------------------------------------------------------------------
# Submodule detection (best-effort, fail-soft)
# ----------------------------------------------------------------------------


def run(cmd: list, cwd: Optional[str] = None) -> Optional[str]:
    """Run a command and return stdout or None on any error."""
    try:
        r = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=30, check=False
        )
        if r.returncode == 0:
            return r.stdout.strip()
    except Exception:
        pass
    return None


def _find_gitmodules_for(abs_src: str) -> Optional[tuple]:
    """Walk parents looking for a .gitmodules; return (gm_path, rel_path)."""
    cur = os.path.dirname(abs_src)
    while cur and cur != "/":
        gm = os.path.join(cur, ".gitmodules")
        if os.path.isfile(gm):
            return gm, os.path.relpath(abs_src, cur)
        cur = os.path.dirname(cur)
    return None


def normalize_remote(url: str) -> str:
    """A submodule URL without a trailing `/` or literal `.git`.

    Not rstrip(".git"), which turns sonic-gnmi into sonic-gnm; not
    removesuffix, which needs Python 3.9+.
    """
    url = url.rstrip("/")
    if url.endswith(".git"):
        url = url[:-len(".git")]
    return url.rstrip("/")


def _submodule_urls(gm: str) -> dict:
    """{path: url} for every submodule a .gitmodules file declares."""
    out: dict = {}
    try:
        with open(gm) as f:
            text = f.read()
    except OSError:
        return out
    for block in re.split(r"^\[submodule ", text, flags=re.M)[1:]:
        p = re.search(r"^\s*path\s*=\s*(\S+)\s*$", block, re.M)
        u = re.search(r"^\s*url\s*=\s*(\S+)\s*$", block, re.M)
        if p and u:
            out[p.group(1).rstrip("/")] = u.group(1)
    return out


def detect_submodule(src_path: str) -> Optional[dict]:
    """{url, commit, describe, root} of the innermost submodule containing
    src_path, or None. `root` is true when src_path is its top directory.
    """
    if not src_path or not os.path.isdir(src_path):
        return None
    abs_src = os.path.abspath(src_path)
    # A submodule's own .gitmodules lists only its nested submodules, so
    # a miss continues upward, stopping at the build tree (the cwd).
    build_root = os.getcwd()
    cur = abs_src
    while True:
        found = _find_gitmodules_for(cur)
        if not found:
            return None
        gm, _ = found
        top = os.path.dirname(gm)
        rel = os.path.relpath(abs_src, top)
        urls = _submodule_urls(gm)
        containing = [p for p in urls if rel == p or rel.startswith(p + "/")]
        if containing:
            path = max(containing, key=len)
            break
        if not top.startswith(build_root.rstrip("/") + "/"):
            return None
        cur = top
    sub_abs = os.path.join(top, path)
    commit = run(["git", "rev-parse", "HEAD"], cwd=sub_abs)
    describe = run(["git", "describe", "--tags", "--always"], cwd=sub_abs)
    return {
        "url": normalize_remote(urls[path]),
        "commit": commit,
        "describe": describe,
        "path": sub_abs,
        "root": rel == path,
    }


def detect_nested_submodules(src_path: str) -> list:
    """Find submodule paths that live *inside* src_path.

    Used to detect the FRR pattern (src/sonic-frr → src/sonic-frr/frr →
    FRRouting/frr) where the outer dir is a sonic-net wrapper holding
    patches + Makefile and the inner dir is upstream.
    """
    if not src_path or not os.path.isdir(src_path):
        return []
    abs_src = os.path.abspath(src_path)
    found = _find_gitmodules_for(abs_src)
    if not found:
        return []
    gm, src_rel = found
    out = []
    try:
        with open(gm) as f:
            text = f.read()
        for block in re.split(r"^\[submodule ", text, flags=re.M)[1:]:
            m = re.search(r"^\s*path\s*=\s*(\S+)\s*$", block, re.M)
            if not m:
                continue
            path = m.group(1)
            # Is this path strictly under src_rel?
            if path == src_rel or not path.startswith(src_rel.rstrip("/") + "/"):
                continue
            u = re.search(r"^\s*url\s*=\s*(\S+)\s*$", block, re.M)
            if not u:
                continue
            url = normalize_remote(u.group(1))
            cur = os.path.dirname(gm)
            sub_abs = os.path.join(cur, path)
            commit = run(["git", "rev-parse", "HEAD"], cwd=sub_abs)
            describe = run(["git", "describe", "--tags", "--always"],
                           cwd=sub_abs)
            out.append({
                "path": path,
                "url": url,
                "commit": commit,
                "describe": describe,
            })
    except Exception as e:
        warn(f"nested-submodule scan failed in {src_path}: {e}")
    return out


# ----------------------------------------------------------------------------
# Upstream Debian source lookup (Pattern A2)
# ----------------------------------------------------------------------------

# Two sources of versions-web data:
#   1. files/build/versions/default/versions-web - committed pins.
#      Carries the "blessed" upstream URLs for things that have been
#      version-promoted (dget'd Debian sources are the main case here).
#   2. target/versions/.../versions-web - written by the wget/curl shim
#      during the current build. Carries everything the build actually
#      fetched, including things not yet promoted (e.g. the kernel
#      source descriptor, which the kernel Makefile wgets directly).
# We scan both so the lookup is correct on first-build before any
# promotion has happened.
_VERSIONS_WEB_SOURCES = [
    os.path.join("files", "build", "versions", "default", "versions-web"),
]

_DSC_URL_RE = re.compile(
    r"^(?P<url>https?://[^=]+?/(?P<pkg>[^/]+)/(?P=pkg)_(?P<ver>[^/]+?)\.dsc)==(?P<md5>[0-9a-f]+)$"
)
_ORIG_URL_RE = re.compile(
    r"^(?P<url>https?://[^=]+?/(?P<pkg>[^/]+)/(?P=pkg)_(?P<ver>[^.]+?)\.orig\.tar\.[^=]+)==(?P<md5>[0-9a-f]+)$"
)


def _collect_versions_web_files() -> list:
    """Return the committed pin file plus any build-time versions-web
    captures under target/versions/."""
    files = []
    for p in _VERSIONS_WEB_SOURCES:
        if os.path.isfile(p):
            files.append(p)
    target = os.environ.get("TARGET_PATH", "target")
    if os.path.isdir(target):
        for root, _, fns in os.walk(os.path.join(target, "versions")):
            for fn in fns:
                if fn == "versions-web":
                    files.append(os.path.join(root, fn))
    return files


def lookup_upstream_debian_source(src_path: str) -> Optional[dict]:
    """For Pattern A2 (dget/wget-based recipes), find the upstream Debian
    source descriptor in versions-web. Returns
        {name, version, dsc_url, dsc_md5, orig_url, orig_md5}
    or None.
    """
    if not src_path:
        return None
    src_basename = os.path.basename(src_path.rstrip("/"))
    if not src_basename:
        return None
    # Special case: sonic-linux-kernel builds Debian's `linux` source.
    lookup_keys = [src_basename]
    if src_basename == "sonic-linux-kernel":
        lookup_keys.append("linux")
    dsc_match = None
    orig_match = None
    for path in _collect_versions_web_files():
        try:
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    m = _DSC_URL_RE.match(line)
                    if m and m.group("pkg") in lookup_keys:
                        dsc_match = m
                        continue
                    m = _ORIG_URL_RE.match(line)
                    if m and m.group("pkg") in lookup_keys:
                        orig_match = m
        except Exception as e:
            warn(f"versions-web scan of {path} failed: {e}")
            continue
        if dsc_match:
            break
    if not dsc_match:
        return None
    info = {
        "name": dsc_match.group("pkg"),
        "version": dsc_match.group("ver"),
        "dsc_url": dsc_match.group("url"),
        "dsc_md5": dsc_match.group("md5"),
    }
    if orig_match:
        info["orig_url"] = orig_match.group("url")
        info["orig_md5"] = orig_match.group("md5")
    return info


# ----------------------------------------------------------------------------
# Patch series detection
# ----------------------------------------------------------------------------


def find_patch_dirs(src_path: str) -> list:
    """The patch directories src_path applies patches from.

    Lives in sbom_cve_refs alongside the patch reader, because
    sbom_extract_vex_from_patches.py needs the same answer: it sweeps
    the tree for these directories rather than for every directory
    holding a *.patch, so the VEX statements and this pedigree cannot
    disagree about which patches the build applies.
    """
    return sbom_cve_refs.patch_dirs(src_path)


def enumerate_patches(patch_dir: str) -> list:
    """Hash every patch the directory applies, and read its CVE claims.

    The patch set comes from sbom_cve_refs.applied_patches, which the
    VEX extractor uses too. This used to require a `series` file and
    return nothing without one, so the five directories whose recipes
    apply patches directly got no pedigree at all — including
    src/thrift/patch, whose 0002-cve-2017-1000487.patch is the one
    patch in the tree that names a CVE in its filename.
    """
    out = []
    for fname in sbom_cve_refs.applied_patches(patch_dir):
        pf = os.path.join(patch_dir, fname)
        try:
            with open(pf, "rb") as pfh:
                blob = pfh.read()
        except OSError as e:
            warn(f"could not read patch {pf}: {e}")
            continue
        h = hashlib.sha256()
        h.update(blob)
        # Read the CVEs off the same bytes we just hashed. Only the
        # high-confidence ones are kept: those are the patch declaring
        # what it fixes, which is what pedigree records. A CVE merely
        # mentioned in passing is not a claim and must not read like
        # one.
        high, _low = sbom_cve_refs.cves_in_text(
            fname, blob.decode("utf-8", errors="replace")
        )
        out.append({
            "name": fname,
            "path": os.path.relpath(pf),
            "sha256": h.hexdigest(),
            "cves": sorted(high),
        })
    return out


def patchset_hash(patch_dirs: list) -> Optional[str]:
    """Aggregate SHA-256 over series + applied *.patch contents.

    Unchanged byte-for-byte for a component with a single patch
    directory and a `series`: its own bytes go in first, then each
    patch in series order. Directories without one hash just the
    patches they apply, so a recipe that patches without quilt still
    gets an identity instead of None. Several directories hash in the
    order patch_dirs returns them.
    """
    h = hashlib.sha256()
    any_applied = False
    try:
        for patch_dir in patch_dirs:
            series = os.path.join(patch_dir, "series")
            if os.path.isfile(series):
                with open(series, "rb") as f:
                    h.update(f.read())
            applied = sbom_cve_refs.applied_patches(patch_dir)
            if not applied:
                continue
            any_applied = True
            for fname in applied:
                with open(os.path.join(patch_dir, fname), "rb") as pfh:
                    h.update(pfh.read())
        if not any_applied:
            return None
        return h.hexdigest()
    except Exception:
        return None


# ----------------------------------------------------------------------------
# PURL construction
# ----------------------------------------------------------------------------


def is_sonic_net_url(url: Optional[str]) -> bool:
    if not url:
        return False
    return "github.com/sonic-net" in url or "github.com/Azure/sonic" in url


# Pattern C — vendor binary suppliers. Used to label SONIC_ONLINE_DEBS
# (Broadcom/Mellanox/Marvell/NVIDIA/Pensando/Arista SDKs) so the SBOM
# records who owns the license terms. The match is a substring against
# the lowercased URL; first hit wins.
_VENDOR_URL_PATTERNS = [
    ("broadcom", "Broadcom Inc."),
    ("sai-broadcom", "Broadcom Inc."),
    ("libsaibcm", "Broadcom Inc."),
    ("mellanox", "NVIDIA / Mellanox"),
    ("nvidia", "NVIDIA"),
    ("bluefield", "NVIDIA / Mellanox"),
    ("doca", "NVIDIA"),
    ("marvell", "Marvell Technology"),
    ("teralynx", "Marvell Technology"),
    ("prestera", "Marvell Technology"),
    ("pensando", "AMD / Pensando"),
    ("aristanetworks", "Arista Networks"),
    ("aristanetwork", "Arista Networks"),
    ("credosai", "Credo"),
    ("bcmpai", "Broadcom Inc."),
    ("p4lang", "P4 Language Consortium"),
    ("openconfig", "OpenConfig"),
]


def _vendor_supplier_from_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    u = url.lower()
    for pat, supplier in _VENDOR_URL_PATTERNS:
        if pat in u:
            return supplier
    return None


_LICENSE_FILE = re.compile(r"(copyright|copying|licen[sc]e|eula)(\.\w+)?",
                           re.IGNORECASE)


def deb_terms(deb: str) -> Optional[dict]:
    """``{path: text}`` of each license file in a .deb; None if unreadable."""
    terms = {}
    try:
        with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", deb],
                              stdout=subprocess.PIPE) as proc, \
                tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            for member in tar:
                path = re.sub(r"^\.?/*", "/", member.name)
                if member.isfile() and _LICENSE_FILE.fullmatch(
                        os.path.basename(path)):
                    terms[path] = tar.extractfile(member).read().decode(
                        "utf-8", errors="replace")
    except (OSError, tarfile.TarError) as e:
        warn(f"could not read {deb} for its license: {e}")
        return None
    return terms


def resolve_license(text: str) -> Optional[str]:
    return sbom_resolve_licenses.resolve_copyright(
        text, sbom_resolve_licenses.LicenseMap(
            sbom_resolve_licenses.DEFAULT_LICENSE_MAP))


def deb_license(terms: Optional[dict], supplier: str) -> Optional[dict]:
    """The licenses[] entry a .deb's own files give. A vendor's always gets
    one, as nothing else can supply its terms."""
    for path in sorted(terms or {}):
        if re.fullmatch(r"/usr/share/doc/[^/]+/copyright", path):
            spdx = resolve_license(terms[path])
            if spdx:
                return {"expression": spdx}
    if not supplier:
        return None
    if terms is None:
        name = "license not determined"
    elif terms:
        name = f"terms in {', '.join(sorted(terms))}"
    else:
        name = "no license terms supplied"
    return {"license": {"name": f"{supplier}: {name}"}}


@functools.lru_cache(maxsize=None)
def tree_license(src_path: str) -> str:
    """SPDX for the license file nearest above ``src_path``, or "".

    The search ends at the top of the submodule. In buildimage's own tree
    it ends below the root, whose license does not speak for a directory
    that only packages someone else's source (src/flashrom).
    """
    build_root = os.getcwd()
    cur = os.path.abspath(src_path)
    while cur.startswith(build_root + "/") and os.path.isdir(cur):
        files = [os.path.join(cur, "debian", "copyright")] + [
            os.path.join(cur, f) for f in sorted(os.listdir(cur))
            if _LICENSE_FILE.fullmatch(f)]
        for path in files:
            if os.path.isfile(path):
                with open(path, errors="replace") as f:
                    spdx = resolve_license(f.read())
                if spdx:
                    return spdx
        if os.path.exists(os.path.join(cur, ".git")):
            break
        cur = os.path.dirname(cur)
    return ""


# Every .deb is `pkg:deb/sonic/<name>@<version>`, including one built from a
# sonic-net submodule. Named after the repository instead, one repository's
# .debs collapsed into one component, and none merged with its installed
# copy. The repository is the .deb's source component.


def _submodule_repo(submodule: dict) -> str:
    """The repository name a submodule URL ends in, without `.git`."""
    repo = (submodule.get("url") or "").rstrip("/").rsplit("/", 1)[-1]
    return repo[:-len(".git")] if repo.endswith(".git") else repo


def _repo_purl(url: str, ref: str) -> Optional[str]:
    """`pkg:github/<owner>/<repo>@<ref>` for a GitHub URL, else None.
    sonic-net repositories (including those once under Azure/) are
    always owned by `sonic-net`.
    """
    m = re.search(r"github\.com[:/]([^/]+)/[^/]+$", normalize_remote(url))
    if not ref or not m:
        return None
    owner = "sonic-net" if is_sonic_net_url(url) else m.group(1)
    return sbom_purl.build("github", _submodule_repo({"url": url}), ref,
                           namespace=owner)


def source_purl(submodule: dict) -> Optional[str]:
    """`pkg:github/<owner>/<repo>@<commit>` of the repository a submodule
    pins, or None."""
    return _repo_purl(submodule.get("url") or "",
                      (submodule.get("commit") or "")[:12])


def source_component(submodule: dict, artifact_filename: str) -> Optional[dict]:
    """The repository an artifact was built from, as a component that
    build_sbom.py hangs off the artifact via sonic:source_deb, like a
    language dependency.
    """
    purl = source_purl(submodule)
    if not purl:
        return None
    commit = submodule.get("commit") or ""
    spdx = tree_license(submodule["path"])
    return {
        "bom-ref": purl,
        "type": "library",
        "name": _submodule_repo(submodule),
        "version": commit[:12],
        "purl": purl,
        **({"licenses": [{"expression": spdx}]} if spdx else {}),
        "externalReferences": [{
            "type": "vcs",
            "url": submodule["url"],
            "comment": f"submodule pinned to {commit}",
        }],
        "properties": [
            {"name": "sonic:fragment_kind", "value": "recipe-emit-source"},
            {"name": "sonic:source_deb", "value": artifact_filename},
            {"name": "sonic:submodule_commit", "value": commit},
        ],
    }


# Recipes that build their .deb in the build container, so the container's
# release is the one the .deb was built for. ONLINE_DEB and COPY_DEB take a
# .deb built elsewhere, for a release nothing here records.
BUILT_DEB_RECIPES = ("MAKE_DEB", "DPKG_DEB", "DERIVED_DEB", "EXTRA_DEB",
                     "PYTHON_STDEB")


def built_here(recipe_type: str, artifact: str) -> bool:
    """Whether this build made the .deb: a derived or extra deb of an
    ONLINE_DEB or COPY_DEB was downloaded or copied with it."""
    if recipe_type not in BUILT_DEB_RECIPES:
        return False
    main = os.environ.get("MAIN_DEB", "")
    if recipe_type not in ("DERIVED_DEB", "EXTRA_DEB") or not main:
        return True
    try:
        with open(os.path.join(os.path.dirname(artifact),
                               main + ".cdx.json")) as f:
            props = json.load(f)["components"][0].get("properties", [])
    except (OSError, ValueError, KeyError, IndexError):
        return True
    return all(p.get("value") in BUILT_DEB_RECIPES for p in props
               if p.get("name") == "sonic:recipe_type")


@functools.lru_cache(maxsize=None)
def build_distro() -> str:
    """`<id>-<version>` of the build container, the release a .deb targets."""
    got = sbom_os_release.read("/etc/os-release", "/usr/lib/os-release")
    return f"{got[0]}-{got[1]}" if got and got[1] else ""


def build_purl(meta: dict) -> str:
    """Construct a PURL appropriate to the artifact + source provenance.

    Assembled through sbom_purl so the version is escaped the way every
    other producer escapes it. A recipe's version comes off the .deb
    filename and routinely carries `+fips` or `+sonic`, which is a
    reserved character; written raw it spelt the same package a
    different way from syft, which escapes it.
    """
    if meta["kind"] == "deb":
        # One identity per .deb (see the note above _submodule_repo).
        return sbom_purl.build(
            "deb", meta["name"], meta["version"], namespace="sonic",
            qualifiers={"arch": meta["arch"]},
        )
    if meta["kind"] == "wheel":
        return sbom_purl.build("pypi", meta["name"], meta["version"])
    if meta["kind"] == "docker":
        return sbom_purl.build(
            "oci", meta["name"], meta["version"],
            qualifiers={"arch": meta["arch"]},
        )
    return sbom_purl.build("generic", meta["name"], meta["version"])


# ----------------------------------------------------------------------------
# Ancestor (pedigree.ancestors[]) construction
# ----------------------------------------------------------------------------


def ancestor_from_submodule(sm: dict) -> dict:
    """Build a pedigree.ancestor entry from a non-sonic-net submodule."""
    ref = sm.get("describe") or (sm.get("commit") or "")[:12]
    purl = (_repo_purl(sm["url"], ref)
            or f"pkg:generic/{sm['url']}@{ref or 'unknown'}")
    return {
        "type": "library",
        "name": sm["url"].rsplit("/", 1)[-1],
        "version": ref,
        "purl": purl,
        "externalReferences": [{
            "type": "vcs",
            "url": sm["url"],
            "comment": f"submodule commit {sm.get('commit', '')}",
        }],
    }


def ancestor_from_debian_source(info: dict) -> dict:
    """Build a pedigree.ancestor entry from a versions-web dget lookup."""
    ext_refs = [{
        "type": "distribution",
        "url": info["dsc_url"],
        "hashes": [{"alg": "MD5", "content": info["dsc_md5"]}],
    }]
    if info.get("orig_url"):
        ext_refs.append({
            "type": "distribution",
            "url": info["orig_url"],
            "hashes": [{"alg": "MD5", "content": info["orig_md5"]}],
            "comment": "original upstream tarball",
        })
    return {
        "type": "library",
        "name": info["name"],
        "version": info["version"],
        "purl": sbom_purl.build(
            "deb", info["name"], info["version"], namespace="debian",
            qualifiers={"distro": build_distro()},
        ),
        "externalReferences": ext_refs,
    }


# ----------------------------------------------------------------------------
# Fragment construction
# ----------------------------------------------------------------------------


def component_type(kind: str) -> str:
    if kind == "docker":
        return "container"
    if kind == "wheel":
        return "library"
    return "library"


def split_csv(value: str) -> list:
    return [x.strip() for x in (value or "").split() if x.strip()]


# ---------------------------------------------------------------------------
# Per-.deb language dependency attribution
#
# For each SONiC-built .deb we extract once with `dpkg-deb -x` and run
# three harvesters against the unpacked tree:
#
#   Rust    cargo-auditable embeds the resolved Cargo dep graph as a
#           zlib-compressed JSON blob in the `.dep-v0` ELF section.
#           rust-audit-info reads it back out.
#   Go      `go build` embeds module info via runtime/debug.BuildInfo
#           (the `.go.buildinfo` ELF section). `go version -m <bin>`
#           prints it as line-oriented text.
#   Python  Wheel-style installs land in `*.dist-info/` directories
#           alongside the importable package. We walk for METADATA
#           files and parse them as RFC 822.
#
# Each emitted component carries:
#       sonic:fragment_kind  = recipe-emit-{rust,go,python}
#       sonic:source_deb     = <the .deb filename that shipped them>
#
# build_sbom.py:build_dependency_graph() reverses sonic:source_deb into
# a dependsOn edge from the .deb's bom-ref to each language-dep
# component, so consumers can walk swss_*.deb -> tokio@1.x or
# sonic-gnmi_*.deb -> github.com/openconfig/gnmi@v0.10 directly.
#
# Scope is .deb-level (not per-binary): if two binaries inside the same
# .deb both link tokio, we emit one tokio component. CVE-blast-radius
# triage operates at the artifact level for our use case.
# ---------------------------------------------------------------------------

# Per-binary tool-execution timeout. rust-audit-info and `go version -m`
# are fast (tens of ms each) on well-formed inputs but could hang on
# corrupt or extremely large ELFs. Don't let one weird .deb wedge the
# whole build.
_LANG_TOOL_TIMEOUT_SECS = 30

# Sentinel env vars so the "tool not available" warnings only fire once
# per build, instead of once per .deb fragment.
_RUST_TOOL_LOGGED = "_SBOM_RUST_AUDIT_INFO_MISSING_LOGGED"
_GO_TOOL_LOGGED = "_SBOM_GO_TOOL_MISSING_LOGGED"

_PYPI_NORM_RE = re.compile(r"[-_.]+")


def _is_elf(path: str) -> bool:
    """Cheap 4-byte magic check for ELF files. Skips symlinks and
    non-files (named pipes, sockets) silently."""
    try:
        if not os.path.isfile(path) or os.path.islink(path):
            return False
        with open(path, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def _pypi_normalize(name: str) -> str:
    """PEP 503 name normalization: lowercase, runs of -_. -> single -."""
    return _PYPI_NORM_RE.sub("-", name).lower()


def _rust_components_from_elf(
    elf_path: str, audit_info_bin: str, deb_filename: str,
) -> list:
    """Run rust-audit-info on one ELF; return CycloneDX components for
    every crate it found. Silent skip on any failure — most binaries
    are non-Rust or built without cargo-auditable.
    """
    try:
        out = subprocess.run(
            [audit_info_bin, elf_path],
            capture_output=True, text=True, check=False,
            timeout=_LANG_TOOL_TIMEOUT_SECS,
        )
    except subprocess.TimeoutExpired:
        warn(f"rust-audit-info timed out on {elf_path}")
        return []
    if out.returncode != 0 or not out.stdout.strip():
        return []
    try:
        data = json.loads(out.stdout)
    except json.JSONDecodeError:
        return []
    pkgs = data.get("packages") or []
    components = []
    for pkg in pkgs:
        name = pkg.get("name")
        version = pkg.get("version")
        if not (name and version):
            continue
        source = pkg.get("source") or "local"
        purl = sbom_purl.build("cargo", name, version)
        comp = {
            "bom-ref": purl,
            "type": "library",
            "name": name,
            "version": version,
            "purl": purl,
            "properties": [
                {"name": "sonic:fragment_kind", "value": "recipe-emit-rust"},
                {"name": "sonic:source_deb", "value": deb_filename},
                {"name": "sonic:source", "value": source},
            ],
        }
        kind = pkg.get("kind")
        if kind:
            comp["properties"].append(
                {"name": "sonic:cargo_kind", "value": str(kind)}
            )
        components.append(comp)
    return components


def _go_components_from_elf(
    elf_path: str, go_bin: str, deb_filename: str,
) -> list:
    """Run `go version -m <elf>` and parse the embedded module graph.

    Format (each module line begins with a leading tab):

        <path>: go1.21.5
        \\tpath\\t<main module path>
        \\tmod\\t<main module>\\t(devel)
        \\tdep\\t<name>\\t<version>\\t<h1-hash>
        \\t=>\\t<name>\\t<version>\\t<h1-hash>    (replacement of previous dep)
        \\tbuild\\t...

    We only care about `dep` and `=>` lines. A `=>` immediately
    following a `dep` line means the dep was replaced; we keep the
    replacement (what actually shipped).
    """
    try:
        out = subprocess.run(
            [go_bin, "version", "-m", elf_path],
            capture_output=True, text=True, check=False,
            timeout=_LANG_TOOL_TIMEOUT_SECS,
        )
    except subprocess.TimeoutExpired:
        warn(f"go version -m timed out on {elf_path}")
        return []
    if out.returncode != 0 or not out.stdout:
        return []
    # `go version -m` prints "<path>: <ver>" for Go binaries; for
    # non-Go ELFs it prints "<path>: go: ..." or returns rc=1. Either
    # way, no module lines follow.
    deps: list = []   # ordered list of (name, version)
    for line in out.stdout.splitlines():
        parts = line.split("\t")
        # Module lines look like ['', '<kind>', '<name>', '<version>', ...]
        if len(parts) < 4 or parts[0] != "":
            continue
        kind = parts[1]
        name = parts[2]
        version = parts[3]
        if not (name and version):
            continue
        if kind == "dep":
            deps.append((name, version))
        elif kind == "=>" and deps:
            # Replacement directive — overwrite the immediately
            # preceding dep so we record what actually shipped.
            deps[-1] = (name, version)
    components = []
    for name, version in deps:
        # A Go module path is a namespace of several segments; the
        # separators between them belong in the identifier, anything
        # inside a segment does not.
        ns, _, base = name.rpartition("/")
        purl = sbom_purl.build("golang", base or name, version,
                               namespace=ns or None)
        components.append({
            "bom-ref": purl,
            "type": "library",
            "name": name,
            "version": version,
            "purl": purl,
            "properties": [
                {"name": "sonic:fragment_kind", "value": "recipe-emit-go"},
                {"name": "sonic:source_deb", "value": deb_filename},
            ],
        })
    return components


def _python_components_from_dist_info(
    tmpdir: str, deb_filename: str,
) -> list:
    """Walk an extracted .deb tree for *.dist-info/METADATA files and
    parse Name + Version out of each. Wheels installed inside a .deb
    (either directly bundled, or staged via pip in the recipe) show up
    here. Older .egg-info directories with PKG-INFO are not parsed;
    dist-info is the modern format and what pip emits since 2020.
    """
    components = []
    seen: set = set()  # (normalized_name, version)
    for root, _, _ in os.walk(tmpdir):
        if not root.endswith(".dist-info"):
            continue
        meta_path = os.path.join(root, "METADATA")
        if not os.path.isfile(meta_path):
            continue
        name = None
        version = None
        try:
            with open(meta_path, errors="replace") as f:
                for line in f:
                    # Headers stop at the first blank line (RFC 822).
                    if not line.strip():
                        break
                    # Continuation lines start with whitespace; ignore
                    # them — Name and Version are always single-line.
                    if line[0] in (" ", "\t"):
                        continue
                    if line.startswith("Name:"):
                        name = line.split(":", 1)[1].strip()
                    elif line.startswith("Version:"):
                        version = line.split(":", 1)[1].strip()
                    if name and version:
                        break
        except OSError:
            continue
        if not (name and version):
            continue
        norm = _pypi_normalize(name)
        key = (norm, version)
        if key in seen:
            continue
        seen.add(key)
        purl = sbom_purl.build("pypi", norm, version)
        components.append({
            "bom-ref": purl,
            "type": "library",
            "name": name,
            "version": version,
            "purl": purl,
            "properties": [
                {"name": "sonic:fragment_kind", "value": "recipe-emit-python"},
                {"name": "sonic:source_deb", "value": deb_filename},
            ],
        })
    return components


def extract_lang_deps_from_deb(deb_path: str, deb_filename: str) -> list:
    """One-shot .deb extraction + Rust + Go + Python harvesters.

    Returns a flat list of CycloneDX components. Each component is
    deduped at .deb scope (one entry per (purl) per .deb regardless
    of how many binaries it appeared in).

    Returns [] when:
      - the .deb doesn't exist or extraction fails
      - the .deb contains no Rust/Go/Python deps to attribute
    """
    if not os.path.exists(deb_path):
        return []

    # Tool availability: warn once per build (via process-env sentinel)
    # if a tool is missing, then skip its harvester. The other two
    # languages still run.
    audit_info = shutil.which("rust-audit-info")
    if not audit_info and not os.environ.get(_RUST_TOOL_LOGGED):
        warn(
            "rust-audit-info not in PATH; .deb-introspected Rust "
            "crate attribution disabled (this enrichment requires "
            "rust-audit-info, installed in slave Dockerfiles)"
        )
        os.environ[_RUST_TOOL_LOGGED] = "1"
    go_bin = shutil.which("go")
    if not go_bin and not os.environ.get(_GO_TOOL_LOGGED):
        warn(
            "go not in PATH; .deb-introspected Go module attribution "
            "disabled (golang-go is normally installed in every slave "
            "image alongside the C/C++ toolchain)"
        )
        os.environ[_GO_TOOL_LOGGED] = "1"

    by_purl: dict = {}   # purl -> component (dedup at .deb scope)
    counts = {"rust": 0, "go": 0, "python": 0, "elfs": 0}

    try:
        with tempfile.TemporaryDirectory(prefix="sbom-lang-deb-") as tmpdir:
            extract = subprocess.run(
                ["dpkg-deb", "-x", deb_path, tmpdir],
                capture_output=True, text=True, check=False,
            )
            if extract.returncode != 0:
                warn(
                    f"dpkg-deb -x failed for {deb_path}: "
                    f"{(extract.stderr or '').strip()[:200]}"
                )
                return []
            # Single ELF walk — both Rust + Go harvesters share it.
            for root, _, files in os.walk(tmpdir):
                for fn in files:
                    path = os.path.join(root, fn)
                    if not _is_elf(path):
                        continue
                    counts["elfs"] += 1
                    if audit_info:
                        for comp in _rust_components_from_elf(
                            path, audit_info, deb_filename,
                        ):
                            if comp["purl"] not in by_purl:
                                by_purl[comp["purl"]] = comp
                                counts["rust"] += 1
                    if go_bin:
                        for comp in _go_components_from_elf(
                            path, go_bin, deb_filename,
                        ):
                            if comp["purl"] not in by_purl:
                                by_purl[comp["purl"]] = comp
                                counts["go"] += 1
            # Python dist-info walk: independent of ELF walk; runs
            # against the same tmpdir.
            for comp in _python_components_from_dist_info(
                tmpdir, deb_filename,
            ):
                if comp["purl"] not in by_purl:
                    by_purl[comp["purl"]] = comp
                    counts["python"] += 1
    except OSError as e:
        warn(f"language-dep attribution failed for {deb_path}: {e}")
        return []

    if not by_purl:
        return []

    info(
        f"lang-attribution: {deb_filename} -> "
        f"{counts['rust']} crates, {counts['go']} go modules, "
        f"{counts['python']} python dists ({counts['elfs']} ELFs scanned)"
    )
    # Sort for stable output ordering across builds.
    return [by_purl[p] for p in sorted(by_purl)]


# Backwards-compatibility alias for any caller still importing the
# Rust-specific name. Kept as a thin wrapper that filters to Rust
# components only.
def extract_rust_deps_from_deb(deb_path: str, deb_filename: str) -> list:
    """Deprecated: use extract_lang_deps_from_deb() instead.
    Returned for backward compatibility; filters to recipe-emit-rust.
    """
    return [
        c for c in extract_lang_deps_from_deb(deb_path, deb_filename)
        if any(p.get("name") == "sonic:fragment_kind"
               and p.get("value") == "recipe-emit-rust"
               for p in c.get("properties", []) or [])
    ]


def _patch_entry(p: dict) -> dict:
    """One CycloneDX pedigree patch record.

    A patch that names the CVEs it fixes records them in resolves[].
    Without that the SBOM says a component was patched but not what the
    patch was for, so a scanner matching CVEs against the unpatched
    upstream version in pedigree.ancestors has no way to tell that we
    already fixed one — and every consumer has to rediscover it.
    """
    # No `hashes` here. CycloneDX's diff object carries `url` and `text` and
    # nothing else, so emitting one made **every document this produces fail
    # validation** — 530 components in a real image, and the whole file
    # rejected by `cyclonedx validate` because of it. The hash is worth keeping
    # (it says which patch was applied, not merely that one was), so it moves
    # to a property on the component, which is where this generator already
    # puts what the format has no field for.
    entry: dict[str, Any] = {
        "type": "unofficial",
        "diff": {"url": f"file://{p['path']}"},
    }
    if p.get("cves"):
        entry["resolves"] = [
            {
                "type": "security",
                "id": cve,
                "references": [
                    f"https://nvd.nist.gov/vuln/detail/{cve}"
                ],
            }
            for cve in p["cves"]
        ]
    return entry


def build_fragment(artifact: str, recipe_type: str) -> dict:
    meta = parse_artifact_name(artifact)
    control = (_deb_control(artifact) if meta["kind"] == "deb" else None) or {}
    # The file and the package can have different names:
    # libsaicredo_1.2.12_amd64.deb installs saicredo-saicredo.
    meta.update(control)
    src_path = os.environ.get("SRC_PATH", "")
    submodule = detect_submodule(src_path) if src_path else None
    patch_dirs = find_patch_dirs(src_path) if src_path else []
    patches = [p for d in patch_dirs for p in enumerate_patches(d)]
    ps_hash = patchset_hash(patch_dirs) if patch_dirs else None

    bom_ref = build_purl(meta)
    recipe_supplier = os.environ.get("ARTIFACT_SUPPLIER", "").strip()

    component: dict[str, Any] = {
        "bom-ref": bom_ref,
        "type": component_type(meta["kind"]),
        "name": meta["name"],
        "version": meta["version"],
        "purl": bom_ref,
        "properties": [
            {"name": "sonic:fragment_kind", "value": "recipe-emit"},
            {"name": "sonic:recipe_type", "value": recipe_type},
            # Where this was built from. Recorded so a dependency read out of
            # a lockfile can be attributed to the thing that was built beside
            # it: a Go module is compiled into a program, and the program is
            # what its go.sum sits next to. Without this the graph has nothing
            # to hang those on and either leaves them out or hangs them off
            # the image, which says the image depends on a Go module.
            *([{"name": "sonic:src_path", "value": src_path}] if src_path else []),
            {"name": "sonic:artifact_filename", "value": meta["filename"]},
        ],
    }

    if meta["kind"] == "deb":
        component["properties"].append(
            {"name": "sonic:arch", "value": meta["arch"]}
        )
        if built_here(recipe_type, artifact):
            # SONiC built it; pedigree names who wrote the source.
            component["supplier"] = {"name": "SONiC"}
            # build_sbom.py's distro when no installed copy names one.
            if build_distro():
                component["properties"].append(
                    {"name": "sonic:build_distro", "value": build_distro()})
        # $(ARTIFACT)_SUPPLIER: the recipe's Makefile downloads the .deb.
        if recipe_supplier:
            component["supplier"] = {"name": recipe_supplier}

    # Honor an explicit per-recipe license override
    # ($(ARTIFACT)_LICENSE in the recipe → ARTIFACT_LICENSE env var here).
    # Useful for SONiC-native debs/wheels that don't ship a debian/copyright
    # — the DEP-5 resolver can't infer their license from /usr/share/doc.
    artifact_license = os.environ.get("ARTIFACT_LICENSE", "").strip()
    if artifact_license:
        component["licenses"] = [{"expression": artifact_license}]
    # build_sbom.py's fallbacks for an artifact with no license of its own.
    for prop, value in (("sonic:source_package", control.get("source")),
                        ("sonic:source_license",
                         # An image is not licensed as its Dockerfile is.
                         src_path and meta["kind"] != "docker"
                         and tree_license(src_path))):
        if value:
            component["properties"].append({"name": prop, "value": value})

    if submodule:
        component["externalReferences"] = [{
            "type": "vcs",
            "url": submodule["url"],
            "comment": f"submodule pinned to {submodule.get('commit', '')}",
        }]
        component["properties"].append(
            {"name": "sonic:submodule_commit",
             "value": submodule.get("commit", "")}
        )

    online_url = os.environ.get("URL", "")
    if recipe_type == "ONLINE_DEB" and online_url:
        component.setdefault("externalReferences", []).append({
            "type": "distribution",
            "url": online_url,
        })
        # Compute SHA-256 of the just-fetched artifact so we have an
        # authoritative hash regardless of whether _SKIP_VERSION was set.
        try:
            h = hashlib.sha256()
            with open(artifact, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            component["hashes"] = [{"alg": "SHA-256", "content": h.hexdigest()}]
        except Exception as e:
            warn(f"could not hash {artifact}: {e}")

        # Pattern C: derive vendor supplier from URL pattern.
        supplier = _vendor_supplier_from_url(online_url)
        if supplier:
            component["supplier"] = {"name": supplier}
            component["properties"].append(
                {"name": "sonic:supplier_source", "value": "vendor_url"}
            )

    if meta["kind"] == "deb" and not artifact_license:
        entry = deb_license(
            deb_terms(artifact),
            component.get("supplier", {}).get("name", "")
            if recipe_type == "ONLINE_DEB" or recipe_supplier else "")
        if entry:
            component["licenses"] = [entry]

    # ---- Ancestor resolution (Pattern A2/A3/A4) ----
    ancestors: list = []

    # Pattern A4: direct non-sonic-net submodule. The submodule IS the
    # upstream. Emit it as ancestor so the component records both the
    # SONiC-rebuilt identity (primary PURL) and the upstream source.
    if submodule and not is_sonic_net_url(submodule.get("url")):
        ancestors.append(ancestor_from_submodule(submodule))

    # Pattern A3: sonic-net wrapper with a nested non-sonic-net
    # submodule (FRR / sonic-pins / gnoi / wpa-supplicant pattern).
    # The nested submodule is the true upstream.
    nested_submodules = detect_nested_submodules(src_path) if src_path else []
    for nested in nested_submodules:
        if not is_sonic_net_url(nested.get("url")):
            ancestors.append(ancestor_from_submodule(nested))

    # The submodule this was built from and any nested in SRC_PATH (a
    # wrapper such as src/wpasupplicant), unless its own PURL names it.
    sources: list = []
    for sm in ([submodule] if submodule else []) + nested_submodules:
        src_comp = source_component(sm, meta["filename"])
        if (src_comp and src_comp["bom-ref"] != bom_ref
                and all(s["bom-ref"] != src_comp["bom-ref"] for s in sources)):
            sources.append(src_comp)

    # Pattern A2: dget-based recipe. Look up the upstream Debian source
    # descriptor in versions-web. Only consider this if SRC_PATH is NOT
    # itself a submodule (which would mean Pattern A1/A4).
    if src_path and not submodule:
        upstream = lookup_upstream_debian_source(src_path)
        if upstream:
            ancestors.append(ancestor_from_debian_source(upstream))

    if patches or ancestors:
        pedigree: dict[str, Any] = {}
        if ancestors:
            pedigree["ancestors"] = ancestors
        if patches:
            pedigree["patches"] = [
                _patch_entry(p) for p in patches
            ]
            # The hash of each patch, beside the pedigree that names it. One
            # property per patch, the path last so the digest reads first.
            for patch in patches:
                component["properties"].append({
                    "name": "sonic:patch_sha256",
                    "value": f"{patch['sha256']}  {patch['path']}",
                })
        if ps_hash:
            pedigree["notes"] = f"patch-set sha256: {ps_hash}"
        component["pedigree"] = pedigree

    main_deb = os.environ.get("MAIN_DEB", "")
    if recipe_type in ("DERIVED_DEB", "EXTRA_DEB") and main_deb:
        component["properties"].append(
            {"name": "sonic:parent_artifact", "value": main_deb}
        )

    depends = split_csv(os.environ.get("DEPENDS", ""))
    rdepends = split_csv(os.environ.get("RDEPENDS", ""))
    if depends:
        component["properties"].append(
            {"name": "sonic:build_depends", "value": " ".join(depends)}
        )
    if rdepends:
        component["properties"].append(
            {"name": "sonic:runtime_depends", "value": " ".join(rdepends)}
        )

    # Language-dep attribution: extract per-binary Rust crates / Go
    # modules + per-dist-info Python packages from any .deb fragment.
    # Non-.deb recipes return []. Timing instrumentation lets the
    # build log show real per-deb cost (Phase E); gated to only log
    # when something was found or when the operation took noticeably
    # long, so we don't spam ~120 zero-line entries per build.
    lang_components: list = []
    if meta["kind"] == "deb":
        t0 = time.monotonic()
        lang_components = extract_lang_deps_from_deb(
            artifact, meta["filename"],
        )
        dt = time.monotonic() - t0
        if lang_components or dt > 1.0:
            info(
                f"lang-deps timing: {meta['filename']} took {dt:.2f}s "
                f"({len(lang_components)} components)"
            )

    fragment = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "properties": [
                {"name": "sonic:fragment_kind", "value": "recipe-emit"},
                {"name": "sonic:recipe_type", "value": recipe_type},
                {"name": "sonic:src_path", "value": src_path},
                {"name": "sonic:platform",
                 "value": os.environ.get("CONFIGURED_PLATFORM", "")},
                {"name": "sonic:arch",
                 "value": os.environ.get("CONFIGURED_ARCH", "")},
            ],
        },
        "components": [component, *sources, *lang_components],
    }
    return fragment


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------


def main() -> int:
    if os.environ.get("ENABLE_SBOM", "n") != "y":
        return 0

    artifact = os.environ.get("ARTIFACT", "")
    recipe_type = os.environ.get("RECIPE_TYPE", "")
    if not artifact or not recipe_type:
        warn("ARTIFACT and RECIPE_TYPE env vars are required")
        return 1

    if not os.path.exists(artifact):
        warn(f"artifact does not exist: {artifact}")
        return 0

    try:
        fragment = build_fragment(artifact, recipe_type)
    except Exception as e:
        warn(f"fragment construction failed for {artifact}: {e}")
        return 1

    out_path = f"{artifact}.cdx.json"
    try:
        with open(out_path, "w") as f:
            json.dump(fragment, f, indent=2, sort_keys=True)
        info(f"wrote {out_path}")
    except Exception as e:
        warn(f"could not write {out_path}: {e}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
