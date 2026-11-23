#!/usr/bin/env python3
"""Forward Make configuration to Bazel and verify its kernel Debian packages."""

import argparse
from contextlib import contextmanager
import ast
import base64
import hashlib
import json
import fcntl
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import platform
import tempfile
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.bazel.ci import resolution, time_vs_image, resources
from tools.bazel.ci.https_download import open_https
from tools.bazel.kernel import remote_bundle
from tools.bazel.kernel.cache_identity import SONIC_REGISTRY, kernel_source_repository, verify_kernel_recipe

MANIFEST = "kernel-packages.json"
PROVENANCE = "kernel-provenance.json"
TARGET = "@sonic_linux_kernel//:kernel_packages"
DEBS_DIRECTORY = Path("target/debs/trixie")
# Keep the exact dependency evidence with Make's DEBs across retained-package hits.
RESOLUTION_DIRECTORY = ".kernel-resolution"
ROOT_RESOLUTION_RECORDS = {"MODULE.bazel.lock": "lock_sha256"}
RESOLUTION_RECORDS = {
    "consumer/MODULE.bazel.lock": "lock_sha256",
    "build/module-graph.json": "graph_sha256",
    "build/kernel-source.json": "kernel_source_json_sha256",
    "build/infra-source.json": "infra_source_json_sha256",
}
KERNEL_PATH = Path("src/sonic-linux-kernel")
DOWNLOADER_CONFIG = Path("tools/bazel/debian_mirrors.cfg")
REGISTRY_PREFIX = SONIC_REGISTRY
DEFAULT_REGISTRY = REGISTRY_PREFIX + "main"
WATCHED = [
    ".gitmodules", "Makefile", "Makefile.work", "rules/linux-kernel.mk", "rules/linux-kernel.dep",
    "tools/bazel/ci/resolution.py", "tools/bazel/ci/time_vs_image.py",
    "tools/bazel/ci/resources.py", "tools/bazel/ci/public_artifacts.py", "tools/bazel/ci/https_download.py",
    "tools/bazel/ci/kernel_make_smoke.py", "rules/config",
    "tools/bazel/kernel", "build_debian.sh", "slave.mk", "Makefile.cache",
    "tools/bazel/ci/kernel_install_smoke.sh", "scripts/build_sbom.py",
    "scripts/sbom_kernel_deb.py", str(KERNEL_PATH), str(DOWNLOADER_CONFIG),
]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def regular(path):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size > 0,
            "expected nonempty regular kernel output: " + str(path))
    return path


def git(workspace, *args, timeout=60):
    return subprocess.check_output(
        ["git", "-c", "safe.directory=" + str(workspace), "-C", str(workspace), *args],
        text=True, timeout=timeout).strip()


def endpoint(value):
    parsed = urllib.parse.urlsplit(value)
    require(parsed.scheme in {"http", "https", "grpc", "grpcs"} and parsed.hostname
            and parsed.username is None and parsed.password is None and not parsed.query
            and not parsed.fragment and not re.search(r"[\s\x00-\x1f]", value),
            "kernel cache needs an HTTP(S) or gRPC(S) endpoint without URL credentials or query parameters")
    return value


def module_declarations(path):
    """Read literal module declarations without executing Starlark."""
    modules = {}
    root = None
    for node in ast.parse(path.read_text()).body:
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if not isinstance(call.func, ast.Name):
            continue
        name = call.func.id
        require(not name.endswith("_override"), "kernel consumer template must not contain module overrides")
        if name not in {"module", "bazel_dep"}:
            continue
        values = {item.arg: ast.literal_eval(item.value) for item in call.keywords}
        if name == "module":
            require(root is None, "duplicate module declaration")
            root = values
        else:
            require(values.get("name") not in modules, "duplicate kernel dependency declaration")
            modules[values["name"]] = values
    return root, modules


def registered_recipe(workspace):
    directory = workspace / "tools/bazel/kernel"
    path = directory / "registered_source.json"
    if not path.exists() and not path.is_symlink():
        require(not (directory / "registered.MODULE.bazel").exists(), "registered kernel recipe is missing")
        return None
    recipe = json.loads(regular(path).read_bytes())
    require(isinstance(recipe, dict) and set(recipe) == {
        "checkout_module_sha256", "source_json_sha256", "source_tree_sha256",
    } and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in recipe.values()),
            "invalid registered kernel packaging digests")
    return recipe


def consumer_modules(workspace, source, kernel_gitlink):
    root, modules = module_declarations(workspace / "tools/bazel/kernel/MODULE.bazel")
    source_root, source_modules = module_declarations(source / "MODULE.bazel")
    require(root == {"name": "sonic-kernel-cache-consumer"}, "unexpected kernel consumer module")
    require(set(modules) == {"sonic-linux-kernel", "sonic-build-infra"},
            "kernel consumer must declare only the kernel and shared tools modules")
    # Registry revisions can add packaging patches to the same upstream module.
    # source.json is checked against the gitlink and resolution lock before use.
    kernel = modules["sonic-linux-kernel"]
    require(source_root.get("name") == "sonic-linux-kernel"
            and kernel.get("repo_name") == "sonic_linux_kernel"
            and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-" + re.escape(kernel_gitlink), kernel.get("version", "")),
            "registered kernel version differs from the checked-out gitlink")
    infra = modules["sonic-build-infra"]
    # A registry overlay can replace the MODULE in the upstream archive. Bind
    # both inputs before using its declared tools; the lock check independently
    # verifies that Bazel resolved and installed this exact overlay.
    recipe = registered_recipe(workspace)
    kernel_recipe = {}
    if recipe:
        registered = regular(workspace / "tools/bazel/kernel/registered.MODULE.bazel")
        require(sha256(source / "MODULE.bazel") == recipe["checkout_module_sha256"],
                "kernel checkout differs from the reviewed registry packaging")
        registered_root, source_modules = module_declarations(registered)
        require(registered_root == {"name": kernel["name"], "version": kernel["version"]},
                "registered kernel packaging identifies a different producer")
        kernel_recipe = {**recipe, "module_sha256": sha256(registered)}
    require(infra == source_modules.get("sonic-build-infra")
            and infra.get("repo_name") == "sonic_build_infra"
            and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-[0-9a-f]{40}", infra.get("version", "")),
            "kernel consumer tools version differs from its source module")
    return {name: value["version"] for name, value in modules.items()}, kernel_recipe


def native_architecture():
    machine = platform.machine()
    require(platform.system() == "Linux" and machine in {"x86_64", "aarch64"},
            "kernel packages require a native Linux AMD64 or ARM64 host")
    return {"x86_64": "amd64", "aarch64": "arm64"}[machine]


def launcher_contract(workspace, source, architecture="amd64"):
    names = {"BAZEL_URL", "BAZEL_SHA256", "HOST_ARCHITECTURES"}
    values = {}
    def literal(node):
        if isinstance(node, ast.Name) and node.id in values:
            return values[node.id]
        if isinstance(node, ast.Dict):
            return {literal(k): literal(v) for k, v in zip(node.keys, node.values)}
        return ast.literal_eval(node)
    for node in ast.parse((source / "tools/bazel/build.py").read_text()).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in names):
            values[node.targets[0].id] = literal(node.value)
    version = (workspace / "tools/bazel/kernel/.bazelversion").read_text().strip()
    require(version == (source / ".bazelversion").read_text().strip()
            and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version),
            "kernel consumer Bazel version differs from its source launcher")
    selected = values.get("HOST_ARCHITECTURES", {}).get(architecture, {})
    suffix = {"amd64": "x86_64", "arm64": "arm64"}.get(architecture)
    require(set(values) == names and suffix
            and selected.get("bazel_url") == "https://releases.bazel.build/" + version + "/release/bazel-" + version + "-linux-" + suffix
            and re.fullmatch(r"[0-9a-f]{64}", selected.get("bazel_sha256", "")),
            "kernel launcher must pin its native Bazel executable")
    return {"execution_strategy": "sandboxed", "architecture": architecture,
            "bazel_version": version, "bazel_sha256": selected["bazel_sha256"]}


CONFIG_KEYS = (
    "CONFIGURED_ARCH", "CONFIGURED_PLATFORM", "BLDENV", "CROSS_BUILD_ENVIRON",
    "MULTIARCH_QEMU_ENVIRON", "KERNEL_VERSION", "KERNEL_ABISUFFIX", "KERNEL_SUBVERSION",
    "KERNEL_FEATURESET", "KVERSION", "ADDITIONAL_BUILD_PROFILES", "SECURE_UPGRADE_MODE",
    "SECURE_UPGRADE_KERNEL_CAFILE", "INCLUDE_EXTERNAL_PATCHES",
    "EXTERNAL_KERNEL_PATCH_URL", "EXTERNAL_KERNEL_PATCH_LOC",
)


def parse_kernel_config(values):
    """Parse Make assignments without interpreting shell or Make expressions."""
    result = {}
    for assignment in values:
        name, separator, value = assignment.partition("=")
        require(separator and name in CONFIG_KEYS, "unknown kernel configuration assignment: " + name)
        require(name not in result, "duplicate kernel configuration assignment: " + name)
        result[name] = value
    return result


def effective_config(workspace, architecture=None, kernel_config=None):
    """Fill standalone defaults; capability validation belongs to the producer."""
    architecture = architecture or native_architecture()
    values = {
        "CONFIGURED_ARCH": architecture, "CONFIGURED_PLATFORM": "vs", "BLDENV": "trixie",
        "CROSS_BUILD_ENVIRON": "n", "MULTIARCH_QEMU_ENVIRON": "n",
        "ADDITIONAL_BUILD_PROFILES": "", "SECURE_UPGRADE_MODE": "no_sign",
        "SECURE_UPGRADE_KERNEL_CAFILE": "", "INCLUDE_EXTERNAL_PATCHES": "n",
        "EXTERNAL_KERNEL_PATCH_URL": "", "EXTERNAL_KERNEL_PATCH_LOC": "",
    }
    contents = (workspace / KERNEL_PATH / "kernel-version.mk").read_text()
    for name in ("KERNEL_VERSION", "KERNEL_ABISUFFIX", "KERNEL_SUBVERSION", "KERNEL_FEATURESET"):
        matches = re.findall(r"^" + name + r"\s*\?=\s*([A-Za-z0-9.+~-]+)\s*$", contents, re.MULTILINE)
        require(len(matches) == 1, "kernel version default must be literal: " + name)
        values[name] = matches[0]
    supplied = {} if kernel_config is None else kernel_config
    require(isinstance(supplied, dict) and set(supplied) <= set(CONFIG_KEYS)
            and all(isinstance(value, str) for value in supplied.values()),
            "kernel configuration must use known string-valued Make assignments")
    values.update(supplied)
    for name in ("CROSS_BUILD_ENVIRON", "MULTIARCH_QEMU_ENVIRON", "INCLUDE_EXTERNAL_PATCHES"):
        if values[name] == "":
            values[name] = "n"
    values.setdefault("KVERSION", values["KERNEL_VERSION"] + values["KERNEL_ABISUFFIX"]
                      + "-" + values["KERNEL_FEATURESET"] + "-"
                      + ("armmp" if values["CONFIGURED_ARCH"] == "armhf" else values["CONFIGURED_ARCH"]))
    mode = values["SECURE_UPGRADE_MODE"]
    if len(mode) >= 2 and mode.startswith('"') and mode.endswith('"'):
        values["SECURE_UPGRADE_MODE"] = mode[1:-1]
    values["SECURE_UPGRADE_MODE"] = values["SECURE_UPGRADE_MODE"] or "no_sign"
    return values


def contract(workspace, architecture=None, kernel_config=None):
    """Derive output names from the effective Make configuration."""
    values = effective_config(workspace, architecture, kernel_config)
    architecture = values["CONFIGURED_ARCH"]
    version = values["KERNEL_VERSION"]
    release = version + "-" + values["KERNEL_SUBVERSION"]
    abi = version + values["KERNEL_ABISUFFIX"]
    feature = values["KERNEL_FEATURESET"]
    kernel = values["KVERSION"]
    expected = {"schema": 4, "architecture": architecture, "host_architecture": architecture,
                "platform": values["CONFIGURED_PLATFORM"],
                "kernel_version": version, "kernel_abi": kernel,
                "package_version": release,
                # Make signs installed boot files during image assembly, after
                # consuming the kernel DEB. Trust configuration is separate.
                "signing": "unsigned",
                "kernel_config": values}
    packages = {}
    for name, arch, kind in (
        ("linux-image-" + kernel + ("" if architecture == "armhf" else "-unsigned"), architecture, "runtime"),
        ("linux-image-" + kernel + "-dbg", architecture, "debug"),
        ("linux-headers-" + kernel, architecture, "headers"),
        ("linux-headers-" + abi + "-common-" + feature, "all", "headers_common"),
        ("linux-kbuild-" + abi, architecture, "kbuild"),
    ):
        packages[name + "_" + release + "_" + arch + ".deb"] = {
            "kind": kind, "package": name, "version": release, "architecture": arch}
    return expected, packages


def source_archives(source):
    """Read the source owner's three literal archive pins without executing it."""
    tree = ast.parse((source / "tools/bazel/sources.bzl").read_text())
    declarations = [node.value for node in tree.body if isinstance(node, ast.Assign)
                    and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == "KERNEL_SOURCES"]
    require(len(declarations) == 1 and isinstance(declarations[0], ast.Dict),
            "kernel source must declare a literal KERNEL_SOURCES map")
    result = []
    for value in declarations[0].values:
        require(isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                and value.func.id == "struct" and not value.args,
                "kernel source archive declarations must be literal structs")
        fields = {item.arg: ast.literal_eval(item.value) for item in value.keywords}
        require(set(fields) == {"name", "sha256"} and isinstance(fields["name"], str)
                and re.fullmatch(r"[0-9a-f]{64}", fields.get("sha256", "")),
                "invalid kernel source archive declaration")
        result.append(fields)
    require(len(result) == 3 and len({item["name"] for item in result}) == 3,
            "kernel source must pin three distinct source archives")
    return sorted(result, key=lambda item: item["name"])


def source_state(workspace, architecture=None, kernel_config=None):
    architecture = architecture or native_architecture()
    configuration = effective_config(workspace, architecture, kernel_config)
    workspace = workspace.resolve(strict=True)
    source = workspace / KERNEL_PATH
    source_commit = git(workspace, "rev-parse", "HEAD")
    require(re.fullmatch(r"[0-9a-f]{40}", source_commit), "invalid buildimage source commit")
    recorded = git(workspace, "ls-tree", "HEAD", "--", str(KERNEL_PATH))
    match = re.fullmatch(r"160000 commit ([0-9a-f]{40})\tsrc/sonic-linux-kernel", recorded)
    require(match is not None, "buildimage must pin the kernel as a gitlink")
    kernel_gitlink = match.group(1)
    require(git(source, "rev-parse", "HEAD") == kernel_gitlink,
            "kernel checkout differs from the buildimage gitlink")
    require(not git(workspace, "diff", "--name-only", "HEAD", "--", *WATCHED),
            "kernel handoff inputs must match the buildimage source commit")
    require(not git(source, "status", "--porcelain=v1", "--untracked-files=all"),
            "kernel checkout must have no tracked or untracked changes")
    selected = ["Makefile", "manage-config", "config.local", "patches-debian", "patches-sonic",
                "tools/bazel/kernel_arch.py", "tools/bazel/stage_kernel.py"]
    tracked = set(git(source, "ls-files", "--", *selected).splitlines())
    actual = {"Makefile", "manage-config", "tools/bazel/kernel_arch.py", "tools/bazel/stage_kernel.py"}
    for name in selected[2:]:
        actual.update(str(path.relative_to(source)) for path in (source / name).rglob("*") if path.is_file())
    require(actual == tracked and all(not (source / name).is_symlink() for name in actual),
            "kernel source inventory differs from its tracked gitlink inputs")
    helper = regular(source / "tools/bazel/kernel_action.py")
    # The pinned helper must resolve its sibling imports independently of the
    # caller's PYTHONPATH/PYTHONSAFEPATH settings.
    identity = subprocess.check_output(
        [sys.executable, "-E", "-B", str(helper), "--source-tree-sha256", str(source)], text=True, timeout=60).strip()
    require(re.fullmatch(r"[0-9a-f]{64}", identity), "invalid kernel checkout source digest")
    # Bind consumption to the checked handoff files, not an unrelated SWSS or
    # buildimage commit. This permits verified reuse without changing package,
    # manifest or provenance timestamps merely because HEAD advanced.
    handoff = git(workspace, "ls-tree", "-r", "HEAD", "--", *WATCHED)
    modules, recipe = consumer_modules(workspace, source, kernel_gitlink)
    return {**({"kernel_recipe": recipe} if recipe else {}),
            "source_commit": source_commit, "consumer_inputs_sha256": hashlib.sha256(handoff.encode()).hexdigest(),
            "kernel_gitlink": kernel_gitlink,
            "source_tree_sha256": identity, "source_archives": source_archives(source),
            "kernel_config": configuration,
            "modules": modules, "launcher": launcher_contract(workspace, source, architecture)}


def verify_tools(tools, architecture):
    inputs = tools.get("input_sha256") if isinstance(tools, dict) else None
    require(isinstance(tools, dict) and tools.get("schema_version") == 1
            and tools.get("kind") == "debian-build-tools" and tools.get("architecture") == architecture
            and isinstance(inputs, list) and inputs
            and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in inputs)
            and inputs == sorted(inputs) and isinstance(tools.get("packages"), dict) and tools["packages"]
            and all(isinstance(name, str) and isinstance(version, str) and name and version
                    for name, version in tools["packages"].items()),
            "kernel build tools must have a declared native runtime identity")
    expected = hashlib.sha256(json.dumps({"architecture": architecture, "inputs": inputs},
                                         sort_keys=True).encode()).hexdigest()
    require(tools.get("identity_sha256") == expected, "kernel build-tool identity differs from its input hashes")


def verify_source_inventory(manifest, expected):
    require(manifest.get("source_tree_sha256") == expected,
            "kernel action source inputs differ from the reviewed kernel source tree")
    files = manifest.get("source_files")
    require(isinstance(files, list) and files and all(
        isinstance(item, dict) and set(item) == {"name", "mode", "sha256"}
        and isinstance(item["name"], str) and item["name"] and item["mode"] in {0o644, 0o755}
        and isinstance(item["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
        for item in files), "kernel manifest omitted its source inventory")
    require(files == sorted(files, key=lambda item: item["name"])
            and len({item["name"] for item in files}) == len(files)
            and hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest() == expected,
            "kernel manifest source inventory differs from its source digest")


def verify(bundle, workspace, *, source=None, architecture=None, kernel_config=None, with_provenance=True):
    bundle = bundle.resolve(strict=True)
    provenance_path = bundle / PROVENANCE
    if with_provenance and provenance_path.is_file():
        provenance = json.loads(provenance_path.read_text())
        if provenance.get("schema") == 3:
            from tools.bazel.kernel.packages import verify as verify_direct
            return verify_direct(bundle, workspace, architecture, kernel_config)
    source = source or source_state(workspace, architecture, kernel_config)
    require(architecture is None or architecture == source["launcher"]["architecture"],
            "kernel verification execution architecture differs from its source")
    require(kernel_config is None or effective_config(workspace, source["launcher"]["architecture"], kernel_config)
            == source["kernel_config"], "kernel verification configuration differs from its source")
    architecture = source["launcher"]["architecture"]
    expected, artifacts = contract(workspace, architecture, source["kernel_config"])
    names = set(artifacts) | {MANIFEST} | ({PROVENANCE} if with_provenance else set())
    require(names <= {path.name for path in bundle.iterdir()}, "kernel package directory has missing files")
    manifest = json.loads(regular(bundle / MANIFEST).read_text())
    require(all(manifest.get(key) == value for key, value in expected.items()),
            "Bazel kernel does not match the requested package configuration")
    # A registered recipe can add or replace files in the pinned checkout.
    expected_tree = source.get("kernel_recipe", {}).get("source_tree_sha256", source["source_tree_sha256"])
    verify_source_inventory(manifest, expected_tree)
    require(manifest.get("source_archives") == source["source_archives"],
            "kernel source archives differ from the pinned kernel checkout")
    verify_tools(manifest.get("build_tools"), architecture)
    entries = manifest.get("packages")
    require(isinstance(entries, list) and len(entries) == len(artifacts)
            and all(isinstance(item, dict) for item in entries)
            and {item.get("name") for item in entries} == set(artifacts),
            "kernel manifest must contain exactly five runtime, debug and development DEBs")
    for item in entries:
        name = item["name"]
        require(all(item.get(key) == value for key, value in artifacts[name].items()),
                "kernel artifact metadata differs: " + name)
        require(type(item.get("size")) is int and item["size"] > 0
                and isinstance(item.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]),
                "invalid kernel artifact digest or size: " + name)
        path = regular(bundle / name)
        require(path.stat().st_size == item["size"] and sha256(path) == item["sha256"],
                "kernel artifact failed size/SHA256 verification: " + name)
        control = subprocess.check_output(
            ["dpkg-deb", "--field", str(path), "Package", "Version", "Architecture"], text=True)
        fields = dict(line.split(": ", 1) for line in control.strip().splitlines())
        require(fields == {key.title(): item[key] for key in ("package", "version", "architecture")},
                "kernel DEB control differs from its manifest: " + name)
    created = manifest.get("created_packages")
    require(isinstance(created, list) and created
            and all(isinstance(item, dict) and isinstance(item.get("name"), str) for item in created)
            and len({item["name"] for item in created}) == len(created),
            "kernel manifest omitted its complete created-package inventory")
    for item in created:
        require(type(item.get("exported")) is bool
                and item.get("architecture") in {expected["architecture"], "all"}
                and item.get("version") == expected["package_version"]
                and re.fullmatch(r"[a-z0-9][a-z0-9.+-]+", item.get("package", ""))
                and item.get("name") == item["package"] + "_" + item["version"] + "_" + item["architecture"] + ".deb"
                and type(item.get("size")) is int and item["size"] > 0
                and re.fullmatch(r"[0-9a-f]{64}", item.get("sha256", ""))
                and (item["exported"] or item.get("kind") == "other"),
                "invalid created-package inventory entry")
    require(sorted([{k: v for k, v in item.items() if k != "exported"}
                    for item in created if item["exported"]], key=lambda item: item["name"])
            == sorted(entries, key=lambda item: item["name"]),
            "exported kernel packages differ from the complete created-package inventory")
    debug = manifest.get("debug", {})
    require(re.fullmatch(r"[0-9a-f]{8,}", debug.get("kernel_build_id", ""))
            and type(debug.get("module_count")) is int and debug["module_count"] > 0
            and re.fullmatch(r"[0-9a-f]{64}", debug.get("module_build_ids_sha256", "")),
            "kernel manifest has no matching runtime/debug build identity")
    result = {"manifest": manifest}
    if with_provenance:
        provenance = json.loads(regular(bundle / PROVENANCE).read_text())
        require(provenance.get("schema") == 2
                and re.fullmatch(r"[0-9a-f]{40}", provenance.get("source_commit", ""))
                and provenance.get("consumer_inputs_sha256") == source["consumer_inputs_sha256"]
                and provenance.get("kernel_gitlink") == source["kernel_gitlink"]
                and provenance.get("modules") == source["modules"]
                and provenance.get("launcher") == source["launcher"]
                and provenance.get("kernel_config") == source["kernel_config"]
                and provenance.get("manifest_sha256") == sha256(bundle / MANIFEST)
                and provenance.get("target") == TARGET,
                "kernel bundle provenance differs from this source invocation")
        selected = provenance.get("resolution", {})
        require(selected.get("kernel_source_kind") == "registry"
                and selected.get("kernel_source_commit") == source["kernel_gitlink"]
                and selected.get("modules") == source["modules"]
                and selected.get("registry") == selected_registry()
                and selected.get("infra_source_commit") == source["modules"]["sonic-build-infra"].rsplit("-", 1)[1]
                and all(isinstance(selected.get(name), str) and re.fullmatch(r"[0-9a-f]{64}", selected[name])
                        for name in ("graph_sha256", "lock_sha256", "infra_source_json_sha256", "kernel_source_json_sha256"))
                and selected.get("graph_inspection", {}).get("module_graph_complete") is True,
                "kernel bundle has no verified registered-source resolution provenance")
        if "kernel_recipe" in source:
            require(selected["kernel_source_json_sha256"] == source["kernel_recipe"]["source_json_sha256"],
                    "kernel bundle resolution differs from the reviewed registry recipe")
        result["provenance"] = provenance
    return result


def selected_registry():
    # Draft CI may select one reviewed registry branch containing its unmerged
    # dependencies. Normal builds keep the maintained endpoint.
    registry = os.environ.get("SONIC_REVIEW_REGISTRY", DEFAULT_REGISTRY)
    require(re.fullmatch(re.escape(REGISTRY_PREFIX) + r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*", registry),
            "SONIC_REVIEW_REGISTRY must select one SONiC registry ref")
    return registry


def configure_registry(workspace):
    rc = workspace / ".bazelrc"
    contents = rc.read_text()
    matches = list(re.finditer(r"^common --registry=(" + re.escape(REGISTRY_PREFIX) + r"\S+)$",
                              contents, re.MULTILINE))
    registries = re.findall(r"(?<!\S)--registry=(\S+)", contents)
    require(len(matches) == 1 and matches[0][1] == DEFAULT_REGISTRY
            and registries == [DEFAULT_REGISTRY, "https://bcr.bazel.build"],
            "kernel workspace must select the SONiC and central registries in order")
    registry = selected_registry()
    if registry != DEFAULT_REGISTRY:
        rc.write_text(contents[:matches[0].start(1)] + registry + contents[matches[0].end(1):])
    return registry


def inspect_resolution(workdir, consumer, source, registry, *, fetch=None):
    graph_path = regular(workdir / "module-graph.json")
    stderr = (workdir / "module-graph.stderr").read_text()
    status = int(regular(workdir / "module-graph.exit-code").read_text())
    graph_text = graph_path.read_text()
    inspection = resolution.inspect_graph_with_diagnostics(graph_text, stderr, status)
    keys = set()

    def visit(node):
        keys.add(node["key"])
        for field in ("dependencies", "indirectDependencies", "cycles"):
            for child in node.get(field, []):
                visit(child)

    visit(json.loads(graph_text))
    kernels = {key for key in keys if key.startswith("sonic-linux-kernel@")}
    require(kernels == {"sonic-linux-kernel@" + source["modules"]["sonic-linux-kernel"]},
            "resolved graph does not contain exactly the registered kernel source module")
    infra_version = source["modules"]["sonic-build-infra"]
    require({key for key in keys if key.startswith("sonic-build-infra@")} == {"sonic-build-infra@" + infra_version},
            "resolved graph selected a different kernel tools module")
    lock = regular(consumer / "MODULE.bazel.lock")
    hashes = json.loads(lock.read_text()).get("registryFileHashes", {})
    def source_url(module, version):
        path = "/modules/" + module + "/" + version
        return registry + path + "/source.json"

    kernel_version = source["modules"]["sonic-linux-kernel"]
    kernel_url = source_url("sonic-linux-kernel", kernel_version)
    require(isinstance(hashes.get(kernel_url), str), "generated lock omitted the kernel source metadata")
    if fetch is None:
        with open_https(kernel_url, "raw.githubusercontent.com", timeout=30) as response:
            kernel_data = response.read(1024 * 1024 + 1)
    else:
        kernel_data = fetch(kernel_url)
    require(len(kernel_data) <= 1024 * 1024 and hashlib.sha256(kernel_data).hexdigest() == hashes[kernel_url],
            "kernel source metadata differs from the tested resolution lock")
    if "kernel_recipe" in source:
        module_url = kernel_url.removesuffix("source.json") + "MODULE.bazel"
        verify_kernel_recipe(source["kernel_recipe"], kernel_data, hashes.get(module_url))
    kernel_metadata = json.loads(kernel_data)
    commit = source["kernel_gitlink"]
    require(kernel_metadata.get("url") == "https://github.com/sonic-net/sonic-linux-kernel/archive/" + commit + ".tar.gz"
            and kernel_metadata.get("strip_prefix") == "sonic-linux-kernel-" + commit,
            "registered kernel source differs from the checked-out gitlink")
    integrity = kernel_metadata.get("integrity", "")
    require(isinstance(integrity, str) and integrity.startswith("sha256-")
            and len(base64.b64decode(integrity[7:], validate=True)) == 32,
            "kernel registry source has no SHA256 integrity")
    (workdir / "kernel-source.json").write_bytes(kernel_data)
    url = source_url("sonic-build-infra", infra_version)
    require(isinstance(hashes.get(url), str) and re.fullmatch(r"[0-9a-f]{64}", hashes[url]),
            "generated lock omitted the selected kernel tools source metadata")
    if fetch is None:
        with open_https(url, "raw.githubusercontent.com", timeout=30) as response:
            data = response.read(1024 * 1024 + 1)
    else:
        data = fetch(url)
    require(len(data) <= 1024 * 1024 and hashlib.sha256(data).hexdigest() == hashes[url],
            "kernel tools source metadata differs from the tested resolution lock")
    metadata = json.loads(data)
    infra_commit = infra_version.rsplit("-", 1)[1]
    require(metadata.get("url") == "https://github.com/sonic-net/sonic-build-infra/archive/" + infra_commit + ".tar.gz"
            and metadata.get("strip_prefix") == "sonic-build-infra-" + infra_commit,
            "kernel tools registry source differs from its module version")
    integrity = metadata.get("integrity", "")
    require(isinstance(integrity, str) and integrity.startswith("sha256-")
            and len(base64.b64decode(integrity[7:], validate=True)) == 32,
            "kernel tools registry source has no SHA256 integrity")
    (workdir / "infra-source.json").write_bytes(data)
    return {"kernel_source_kind": "registry", "kernel_source_commit": source["kernel_gitlink"],
            "modules": source["modules"], "registry": registry, "infra_source_commit": infra_commit,
            "graph_sha256": sha256(graph_path), "lock_sha256": sha256(lock),
            "infra_source_json_sha256": hashlib.sha256(data).hexdigest(),
            "kernel_source_json_sha256": hashlib.sha256(kernel_data).hexdigest(), "graph_inspection": inspection}


def debs_path(workspace, directory=None):
    directory = workspace / (directory if directory is not None else DEBS_DIRECTORY)
    require(not directory.is_symlink(), "kernel DEB directory must not be a symlink")
    return directory.resolve()


@contextmanager
def package_lock(workspace):
    target = workspace / "target"
    target.mkdir(exist_ok=True)
    require(not target.is_symlink(), "kernel target directory must not be a symlink")
    descriptor = os.open(target / ".bazel-kernel.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def retain_resolution(state, destination, selected, records=RESOLUTION_RECORDS):
    """Keep the private records by digest even if Make reuses the DEBs later."""
    destination.mkdir(parents=True, exist_ok=True)
    directory = destination / RESOLUTION_DIRECTORY
    require(not directory.is_symlink(), "kernel resolution directory must not be a symlink")
    directory.mkdir(mode=0o700, exist_ok=True)
    for relative, field in records.items():
        digest = selected[field]
        require(re.fullmatch(r"[0-9a-f]{64}", digest), "invalid kernel resolution hash")
        retained = directory / digest
        if retained.exists() or retained.is_symlink():
            require(sha256(regular(retained)) == digest, "corrupt retained kernel resolution record")
            continue
        with tempfile.TemporaryDirectory(dir=directory) as temporary:
            incoming = Path(temporary) / digest
            shutil.copyfile(regular(state / relative), incoming)
            require(sha256(incoming) == digest, "kernel resolution record changed during publication")
            incoming.replace(retained)


def stage_outputs(workdir, destination, workspace, source, selected):
    """Publish verified Bazel outputs once into Make's shared DEB directory."""
    architecture = source["launcher"]["architecture"]
    require(source_state(workspace, architecture, source["kernel_config"]) == source, "kernel handoff source changed during the build")
    workdir = workdir.resolve(strict=True)
    names = {}
    for line in regular(workdir / "output-paths.txt").read_text().splitlines():
        path = Path(line)
        require(path.is_absolute() and path.is_relative_to(workdir) and ".." not in path.parts,
                "kernel output must be an absolute path within the build directory")
        candidate = path.resolve(strict=True)
        require(candidate.is_relative_to(workdir), "kernel output escapes its build output root")
        regular(candidate)
        require(path.name not in names, "duplicate kernel output: " + path.name)
        names[path.name] = candidate
    expected = set(contract(workspace, architecture, source["kernel_config"])[1]) | {MANIFEST}
    require(set(names) == expected, "kernel target returned an unexpected output set")
    destination = debs_path(workspace, destination)
    destination.mkdir(parents=True, exist_ok=True)
    # Copy each output once. Renaming these temporary files publishes the set
    # without another persistent package collection or modifying other DEBs.
    with tempfile.TemporaryDirectory(prefix=".kernel-", dir=destination) as temporary:
        incoming = Path(temporary)
        for name, path in names.items():
            with path.open("rb") as src, (incoming / name).open("xb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
        verify(incoming, workspace, source=source, architecture=architecture, with_provenance=False)
        provenance = {"schema": 2, "source_commit": source["source_commit"],
                      "consumer_inputs_sha256": source["consumer_inputs_sha256"], "kernel_gitlink": source["kernel_gitlink"],
                      "modules": source["modules"], "launcher": source["launcher"],
                      "kernel_config": source["kernel_config"],
                      "manifest_sha256": sha256(incoming / MANIFEST),
                      "target": TARGET, "resolution": selected}
        (incoming / PROVENANCE).write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
        result = verify(incoming, workspace, source=source, architecture=architecture)
        install_verified(incoming, destination, workspace, source, expected)
        return result


def install_verified(incoming, destination, workspace, source, expected):
    """Install into Make's DEB directory under the package lock, with provenance last."""
    architecture = source["launcher"]["architecture"]
    require(source_state(workspace, architecture, source["kernel_config"]) == source, "kernel handoff source changed during publication")
    install_files(incoming, destination, expected)


def install_files(incoming, destination, expected):
    """Move staged packages under the caller's package lock, installing provenance last."""
    changed = []
    for name in sorted(expected) + [PROVENANCE]:
        old = destination / name
        require(not old.is_symlink() and (not old.exists() or old.is_file()),
                "kernel destination must be a regular file: " + str(old))
        if not old.exists() or sha256(old) != sha256(incoming / name):
            changed.append(name)
    if changed:
        # This receipt is the completion marker. A failed/partial publication
        # cannot masquerade as the previous successfully verified package set.
        (destination / PROVENANCE).unlink(missing_ok=True)
        for name in changed:
            if name != PROVENANCE:
                (incoming / name).replace(destination / name)
        (incoming / PROVENANCE).replace(destination / PROVENANCE)


def plan(workspace, state, remote_cache, upload, *, architecture=None, kernel_config=None, ca_bundle=None, java_trust_store=None, distdir=None, cache_directory=None, debs_directory=None):
    workspace = workspace.resolve(strict=True)
    state = state.resolve()
    require(state != workspace and state not in workspace.parents and not state.exists(),
            "kernel state must be a new dedicated directory that does not contain the workspace")
    make_inputs = debs_path(workspace, debs_directory)
    require(state != make_inputs and state not in make_inputs.parents and make_inputs not in state.parents,
            "kernel state and Make input directory must not overlap")
    source = source_state(workspace, architecture, kernel_config)
    architecture = source["launcher"]["architecture"]
    source_directory = None
    if distdir:
        directory = Path(distdir).resolve(strict=True)
        require(directory.is_dir(), "kernel source archive directory must exist")
        require(state != directory and state not in directory.parents and directory not in state.parents,
                "kernel state and source archive directory must not overlap")
        expected_archives = {item["name"]: item["sha256"] for item in source["source_archives"]}
        require({path.name for path in directory.iterdir()} == set(expected_archives),
                "kernel source archive directory must contain exactly the pinned archives")
        files = []
        for name, expected_sha256 in sorted(expected_archives.items()):
            path = regular(directory / name)
            require(sha256(path) == expected_sha256, "kernel source archive SHA256 differs: " + name)
            files.append({"name": name, "sha256": expected_sha256, "size": path.stat().st_size})
        source_directory = {"path": str(directory), "files": files}
    registry = selected_registry()
    managed_rc = os.environ.get("SONIC_BAZEL_REMOTE_ONLY_RC")
    if managed_rc:
        require(not (cache_directory or remote_cache or upload),
                "runner-managed caching cannot be combined with explicit kernel cache options")
        require(Path(managed_rc).is_absolute() and not any(c in managed_rc for c in "\r\n"),
                "runner cache configuration must be an absolute path on one line")
        regular(Path(managed_rc))
    if remote_cache:
        remote_cache = endpoint(remote_cache)
    require(not upload or remote_cache, "remote upload requires an explicit cache endpoint")
    repository_cache = state / "repository-cache"
    disk_cache = None
    if cache_directory:
        cache_directory = Path(cache_directory).resolve()
        require(cache_directory not in {workspace, Path("/"), Path.home()}
                and cache_directory not in workspace.parents,
                "kernel cache must be a dedicated directory")
        # Use one writable namespace for unprivileged builds. Older worker
        # caches may be root-owned; do not change their ownership or contents.
        repository_cache = cache_directory / "kernel-linux-sandbox/repository_cache"
        disk_cache = cache_directory / "kernel-linux-sandbox/disk_cache"
    command = [sys.executable, "-B", str(workspace / KERNEL_PATH / "tools/bazel/build.py"),
               "--workspace", str(state / "consumer"), "--work-dir", str(state / "build"),
               "--repository-cache", str(repository_cache),
               "--target", TARGET, "--architecture", architecture,
               "--kernel-config", json.dumps(source["kernel_config"], sort_keys=True, separators=(",", ":"))]
    if remote_cache:
        command += ["--remote-cache", remote_cache]
    if disk_cache:
        command += ["--disk-cache", str(disk_cache)]
    if not upload:
        command.append("--remote-cache-read-only")
    if source_directory:
        command += ["--distdir", source_directory["path"]]
    trust = {}
    for option, path in (("ca-bundle", ca_bundle), ("java-trust-store", java_trust_store)):
        if path:
            path = regular(Path(path).resolve(strict=True))
            if option == "ca-bundle":
                require("PRIVATE KEY" not in path.read_text(), "CA bundle must not contain a private key")
            command += ["--" + option, str(path)]
            trust[option.replace("-", "_") + "_sha256"] = sha256(path)
    return {"schema": 1, "source": source, "registry": registry, "target": TARGET,
            "source_kind": "registry", "state": str(state), "debs_directory": str(make_inputs),
            "remote_cache": remote_cache, "upload_local_results": upload,
            "disk_cache": str(disk_cache) if disk_cache else None,
            "runner_cache_rc": managed_rc or None, "execution_trust": trust, "distdir": source_directory,
            "argv": command}


def build(workspace, state, remote_cache, upload, **options):
    with package_lock(workspace.resolve(strict=True)):
        return _build(workspace, state, remote_cache, upload, **options)


def _build(workspace, state, remote_cache, upload, *, architecture=None, kernel_config=None, ca_bundle=None, java_trust_store=None, distdir=None, cache_directory=None, debs_directory=None, execute=None, fetch=None):
    prepared = plan(workspace, state, remote_cache, upload,
                    architecture=architecture, kernel_config=kernel_config, ca_bundle=ca_bundle, java_trust_store=java_trust_store,
                    distdir=distdir, cache_directory=cache_directory, debs_directory=debs_directory)
    workspace = workspace.resolve(strict=True)
    architecture = prepared["source"]["launcher"]["architecture"]
    state = Path(prepared["state"])
    state.mkdir(parents=True, mode=0o700, exist_ok=False)
    consumer = state / "consumer"
    shutil.copytree(workspace / "tools/bazel/kernel", consumer)
    resource_policy = ""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        # The pinned producer launcher passes --jobs=1.
        resource_policy = 'flag_policies { flag_name: "jobs" use_default {} }'
        with (consumer / ".bazelrc").open("a") as rc:
            rc.write(f"\nstartup --host_jvm_args=-Xmx{resources.JVM_HEAP_MB}m\n")
            rc.write("build " + resources.build_options()[0] + "\n")
    shutil.copyfile(regular(workspace / DOWNLOADER_CONFIG), consumer / DOWNLOADER_CONFIG.name)
    require(configure_registry(consumer) == prepared["registry"], "kernel registry selection changed")
    if prepared["runner_cache_rc"]:
        # The pinned build.py skips the home RC and passes --repository_cache
        # on the command line. Import the worker's remote cache settings and
        # keep that launcher option from re-enabling a local repository cache.
        policy = resource_policy + ('flag_policies { flag_name: "repository_cache" set_value { '
                  'flag_value: "" behavior: FINAL_VALUE_IGNORE_OVERRIDES } }')
        with (consumer / ".bazelrc").open("a") as rc:
            rc.write("\nimport " + shlex.quote(prepared["runner_cache_rc"]) + "\n")
            # build.py also skips the system RC that configures Squid on native workers.
            rc.write("try-import /run/sonic-native-apt/bazel-source.bazelrc\n")
            rc.write("startup --invocation_policy=" + shlex.quote(policy) + "\n")
    elif resource_policy:
        with (consumer / ".bazelrc").open("a") as rc:
            rc.write("startup --invocation_policy=" + shlex.quote(resource_policy) + "\n")
    (state / "plan.json").write_text(json.dumps(prepared, indent=2, sort_keys=True) + "\n")
    timings = None
    if os.environ.get("SONIC_VS_IMAGE_TIMINGS") == "1":
        timings = time_vs_image.start_recipe(workspace, "linux-kernel", ["launcher"],
                                             ["build", "cquery", "mod"], ["stage-debs"])
        # The verified launcher sets the build profile path on its command line.
        # The queries use the private consumer workspace's RC.
        with (consumer / ".bazelrc").open("a") as rc:
            rc.write("\ncommon --noslim_profile\n")
            for command in ("cquery", "mod"):
                profile = shlex.quote(str(timings / f"{command}.profile.json.gz"))
                rc.write(f"{command} --profile={profile}\n")
    try:
        with time_vs_image.time_phase(timings, "launcher"):
            if execute is None:
                subprocess.run(prepared["argv"], cwd=workspace, check=True)
            else:
                execute(prepared["argv"], workspace)
    finally:
        if timings is not None:
            for name, destination in (("profile.json.gz", "build.profile.json.gz"),
                                      ("build.log", "build.log"),
                                      ("module-graph.stderr", "module-graph.stderr")):
                source = state / "build" / name
                if source.is_file() and not source.is_symlink():
                    shutil.copyfile(source, timings / destination)
            time_vs_image.preserve_bep(state / "build/bep.json", timings / "build.bep.json")
    invocation = json.loads(regular(state / "build/invocation.json").read_text())
    require(invocation.get("schema") == 3 and invocation.get("target") == TARGET
            and invocation.get("execution_strategy") in ("linux-sandbox", "sandboxed")
            and type(invocation.get("uid")) is int and invocation["uid"] > 0
            and invocation.get("bazel_version") == prepared["source"]["launcher"]["bazel_version"]
            and invocation.get("bazel_sha256") == prepared["source"]["launcher"]["bazel_sha256"]
            and invocation.get("kernel_config") == prepared["source"]["kernel_config"]
            and invocation.get("architecture") == architecture
            and invocation.get("host_architecture") == architecture
            and invocation.get("host_machine") == {"amd64": "x86_64", "arm64": "aarch64"}[architecture]
            and invocation.get("remote_cache") == prepared["remote_cache"]
            and invocation.get("remote_cache_read_only") is (not prepared["upload_local_results"])
            and invocation.get("disk_cache") == prepared["disk_cache"],
            "kernel launcher invocation differs from the prepared source build")
    selected = inspect_resolution(state / "build", consumer, prepared["source"], prepared["registry"], fetch=fetch)
    with time_vs_image.time_phase(timings, "stage-debs"):
        destination = Path(prepared["debs_directory"])
        retain_resolution(state, destination, selected)
        result = stage_outputs(state / "build", destination, workspace, prepared["source"], selected)
    receipt = {"schema": 1, "plan": prepared, "result": result}
    (state / "kernel-receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    return receipt


def remove_build_tree(path):
    """Remove disposable Bazel output, including read-only toolchain directories."""
    pending = [Path(path)]
    while pending:
        directory = pending.pop()
        mode = directory.lstat().st_mode
        require(stat.S_ISDIR(mode), "unexpected kernel build output directory")
        # Unlinking needs write access to the parent directory, not the file.
        # Never chmod files (which may be hardlinked into a shared cache) or
        # follow symlinks into retained packages, caches or other workspaces.
        if mode & stat.S_IRWXU != stat.S_IRWXU:
            directory.chmod(stat.S_IMODE(mode) | stat.S_IRWXU, follow_symlinks=False)
        with os.scandir(directory) as entries:
            pending.extend(Path(entry.path) for entry in entries
                           if entry.is_dir(follow_symlinks=False))
    shutil.rmtree(path)


def ensure(workspace, *, architecture=None, kernel_config=None, state=None, cache_directory=None,
           remote_cache=None, upload=False, ca_bundle=None,
           java_trust_store=None, distdir=None, debs_directory=None, builder=None):
    """Verify/reuse or build the kernel packages in Make's normal DEB directory."""
    workspace = workspace.resolve(strict=True)
    with package_lock(workspace):
        source = source_state(workspace, architecture, kernel_config)
        architecture = source["launcher"]["architecture"]
        destination = debs_path(workspace, debs_directory)
        remote_reuse_requested = remote_cache and os.environ.get("SONIC_VS_KERNEL_REMOTE_REUSE") == "1"
        use_remote_bundle = remote_reuse_requested and not any((distdir, ca_bundle, java_trust_store))
        provenance = destination / PROVENANCE
        if provenance.exists() or provenance.is_symlink():
            recorded = json.loads(regular(provenance).read_text())
            # Matching retained outputs must pass byte/control/provenance checks.
            # Corruption must not silently trigger a replacement compilation.
            identity = ("kernel_gitlink", "modules", "launcher", "consumer_inputs_sha256", "kernel_config")
            if all(recorded.get(name) == source[name] for name in identity):
                expected = contract(workspace, architecture, source["kernel_config"])[1]
                missing = [name for name in expected if not (destination / name).exists()
                           and not (destination / name).is_symlink()]
                if not missing:
                    result = verify(destination, workspace, source=source, architecture=architecture)
                    require(source_state(workspace, architecture, source["kernel_config"]) == source,
                            "kernel source changed during retained-package verification")
                    if not remote_reuse_requested:
                        return {"schema": 1, "reused": True, "debs_directory": str(destination), "result": result}
                    # CI validates the current resolution even if an earlier Make step staged the DEBs.
                else:
                    # Make clean may remove one or all DEBs. Rematerialize them using
                    # Bazel's cache, while still refusing corrupted retained bytes.
                    manifest = json.loads(regular(destination / MANIFEST).read_text())
                    require(sha256(destination / MANIFEST) == recorded.get("manifest_sha256"),
                            "retained kernel manifest differs from its provenance")
                    for item in manifest["packages"]:
                        name = item["name"]
                        require(name in expected, "unexpected retained kernel package")
                        if name not in missing:
                            path = regular(destination / name)
                            require(sha256(path) == item["sha256"] and path.stat().st_size == item["size"],
                                    "kernel artifact failed size/SHA256 verification: " + name)
        else:
            owned = set(contract(workspace, architecture, source["kernel_config"])[1]) | {MANIFEST}
            require(not any((destination / name).exists() or (destination / name).is_symlink() for name in owned),
                    "kernel package publication is incomplete: missing provenance; rerun prepare.py build "
                    "with a new --state-dir and the same --debs-directory")
        registry = selected_registry()
        if use_remote_bundle and (workspace / remote_bundle.INPUT_INDEX).is_file():
            destination.mkdir(parents=True, exist_ok=True)
            expected = set(contract(workspace, architecture, source["kernel_config"])[1]) | {MANIFEST}
            with tempfile.TemporaryDirectory(prefix=".kernel-restore-", dir=destination) as temporary:
                incoming = Path(temporary)
                try:
                    index = remote_bundle.restore(workspace, incoming, expected - {MANIFEST}, source, registry, remote_cache)
                    result = verify(incoming, workspace, source=source, architecture=architecture)
                    # A restore verifies the original provenance and dependency lock without
                    # creating Bazel's module graph or local source records. Keep the index
                    # that passed those checks for the VS artifact collector in this run.
                    remote_bundle.save_index(workspace, index, remote_bundle.RESTORED_INDEX)
                except remote_bundle.RESTORE_ERRORS as error:
                    print(f"Kernel remote bundle unavailable; using Bazel: {error}", file=sys.stderr)
                else:
                    install_verified(incoming, destination, workspace, source, expected)
                    if upload:
                        try:
                            remote_bundle.save_index(workspace, index)
                        except OSError as error:
                            print(f"Kernel remote index publication skipped: {error}", file=sys.stderr)
                    return {"schema": 1, "reused": True, "reuse_source": "remote",
                            "debs_directory": str(destination), "result": result}
        temporary_state = state is None
        if temporary_state:
            states = workspace / "target/bazel-kernel-state"
            require(not states.is_symlink(), "kernel state directory must not be a symlink")
            states.mkdir(exist_ok=True)
            state = Path(tempfile.mkdtemp(prefix=architecture + "-", dir=states))
            state.rmdir()  # build() deliberately requires a fresh state path.
        else:
            state = Path(state).resolve()
        build_function = builder or _build
        receipt = build_function(workspace, state, remote_cache, upload,
                                 architecture=architecture, kernel_config=source["kernel_config"], cache_directory=cache_directory,
                                 ca_bundle=ca_bundle, java_trust_store=java_trust_store, distdir=distdir,
                                 debs_directory=destination)
        require(source_state(workspace, architecture, source["kernel_config"]) == source, "kernel source changed during automatic build")
        result = verify(destination, workspace, source=source, architecture=architecture)
        if use_remote_bundle and upload:
            try:
                index = remote_bundle.publish(workspace, destination, state / "consumer/MODULE.bazel.lock",
                                              result, source, registry, remote_cache)
                remote_bundle.save_index(workspace, index)
            except remote_bundle.RESTORE_ERRORS as error:
                print(f"Kernel remote bundle publication skipped: {error}", file=sys.stderr)
        if temporary_state:
            # Bazel's persistent caches own reusable compilation results. Keep
            # lightweight resolution/build evidence, not another full kernel tree.
            for path in (state / "build/output", state / "repository-cache"):
                if path.exists():
                    require(path.is_dir() and not path.is_symlink(), "unexpected kernel build output directory")
                    remove_build_tree(path)
        return {"schema": 1, "reused": False, "debs_directory": str(destination), "result": result,
                "plan": receipt["plan"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "build", "ensure", "verify"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--debs-directory", type=Path,
                        help="normal Make DEB directory (default: target/debs/trixie)")
    parser.add_argument("--architecture", choices=("amd64", "arm64"), default=native_architecture(),
                        help="native execution architecture; CONFIGURED_ARCH selects the kernel target")
    parser.add_argument("--kernel-config", action="append", default=[], metavar="NAME=VALUE",
                        help="effective Make kernel configuration (repeat for each variable)")
    parser.add_argument("--remote-cache")
    parser.add_argument("--upload-local-results", action="store_true")
    parser.add_argument("--ca-bundle", type=Path)
    parser.add_argument("--java-trust-store", type=Path,
                        help="Java trust store; overrides SONIC_BAZEL_JAVA_TRUST_STORE for build commands")
    parser.add_argument("--distdir", type=Path)
    parser.add_argument("--cache-directory", type=Path,
                        help="persistent Bazel download/action cache visible to this process")
    args = parser.parse_args()
    # Managed builders own certificate policy. Keep this optional default out
    # of verification-only calls, which do not download or invoke Bazel.
    if args.command in {"ensure", "plan", "build"} and args.java_trust_store is None:
        configured_trust = os.environ.get("SONIC_BAZEL_JAVA_TRUST_STORE")
        if configured_trust:
            args.java_trust_store = Path(configured_trust)
    workspace = args.workspace.resolve(strict=True)
    configuration = parse_kernel_config(args.kernel_config)
    if args.command == "ensure":
        with time_vs_image.log_make_phase("kernel-prep"):
            result = ensure(workspace, architecture=args.architecture, kernel_config=configuration, state=args.state_dir,
                            cache_directory=args.cache_directory, remote_cache=args.remote_cache,
                            upload=args.upload_local_results,
                            ca_bundle=args.ca_bundle, java_trust_store=args.java_trust_store, distdir=args.distdir,
                            debs_directory=args.debs_directory)
    elif args.command in {"plan", "build"}:
        if args.state_dir is None:
            parser.error("plan/build require --state-dir")
        function = plan if args.command == "plan" else build
        result = function(workspace, args.state_dir, args.remote_cache, args.upload_local_results,
                          architecture=args.architecture, kernel_config=configuration, ca_bundle=args.ca_bundle,
                          java_trust_store=args.java_trust_store, distdir=args.distdir,
                          cache_directory=args.cache_directory, debs_directory=args.debs_directory)
    else:
        if args.state_dir or args.remote_cache or args.upload_local_results or args.ca_bundle or args.java_trust_store or args.distdir or args.cache_directory:
            parser.error("verify does not accept build options")
        result = verify(debs_path(workspace, args.debs_directory), workspace, architecture=args.architecture, kernel_config=configuration)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
