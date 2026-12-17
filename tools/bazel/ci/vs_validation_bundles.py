"""Publish installer exports, configured OCI inputs and fixtures for CI consumers."""

import argparse
import errno
from functools import lru_cache
import gzip
import hashlib
import io
import json
import re
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import NamedTemporaryFile, TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from tools.bazel.ci import vs_component_artifacts
from tools.bazel.ci.build import execution_root_from_bep
from tools.bazel.ci.artifact_validation import require, sha
from tools.bazel.ci.vs_container_validation import PMON, static_i386_files
from tools.bazel.oci import oci_inventory
from tools.bazel.oci.boot_layout import direct_layout_for_archive
from tools.bazel.oci.package_state import file_bytes

BASE = "docker-base-trixie"
CONFIG = "docker-config-engine-trixie"
SWSS = "docker-swss-layer-trixie"
P4RT = "docker-sonic-p4rt"
# Each shared image needs its parent's inventory before its own probe can be staged.
PARENTS = (BASE, CONFIG, SWSS)
MAKE_FEATURES = {
    "docker-sonic-gnmi": ("dialout_enabled", "@sonic_gnmi//tools/bazel:enable_dialout"),
    PMON: ("pddf_enabled", "//dockers/docker-platform-monitor:pddf"),
}
DASH_LOCK = "@sonic_build_infra//apt:apt.lock.json"
APT_REPORT_FAMILIES = {"docker-orchagent", "docker-sonic-gnmi", "docker-sonic-otel", "docker-dash-engine", P4RT}

# The baseline is the owner's declared runtime OCI parent. A debug companion
# also has the selected runtime inventory in its own bundle.
PARENT_IMAGES = {
    CONFIG: BASE, "docker-dash-engine": BASE,
    "docker-dhcp-relay": CONFIG,
    SWSS: CONFIG, "docker-database": CONFIG, "docker-eventd": CONFIG, "docker-gbsyncd-vs": CONFIG,
    "docker-lldp": CONFIG, "docker-mux": CONFIG, "docker-orchagent": CONFIG, PMON: CONFIG,
    "docker-router-advertiser": CONFIG, "docker-snmp": CONFIG, "docker-sonic-gnmi": CONFIG,
    "docker-sonic-redfish": CONFIG,
    "docker-sonic-mgmt-framework": CONFIG, "docker-sonic-otel": CONFIG, P4RT: CONFIG,
    "docker-syncd-vs": CONFIG, "docker-sysmgr": CONFIG,
    "docker-gnmi-sidecar": CONFIG, "docker-restapi-sidecar": CONFIG,
    "docker-gnmi-watchdog": "docker-sonic-gnmi", "docker-bmp-watchdog": CONFIG,
    "docker-restapi-watchdog": CONFIG,
    "docker-dash-ha": SWSS, "docker-fpm-frr": SWSS, "docker-hft": SWSS, "docker-macsec": SWSS,
    "docker-iccpd": SWSS,
    "docker-sflow": SWSS, "docker-teamd": SWSS,
}
FULL_PARENT_INVENTORY = PARENT_IMAGES.keys() - {CONFIG, PMON, "docker-syncd-vs"}

# These owners validate the contents of allowed account merges. The remaining
# files, including gshadow, are compared using the complete filesystem hashes.
GROUP_CHECKS = {
    "docker-dash-engine", "docker-dash-ha", "docker-gbsyncd-vs", "docker-macsec", "docker-orchagent", "docker-sflow",
    "docker-sonic-gnmi", "docker-sonic-mgmt-framework", "docker-sonic-otel", P4RT, "docker-sysmgr",
}
ACCOUNT_PATHS = ("etc/group", "etc/passwd")


def family(archive):
    return archive.removesuffix(".gz").removesuffix("-dbg")


def validation_parents(archives):
    if "docker-gnmi-watchdog.gz" in archives:
        return (*PARENTS, PARENT_IMAGES["docker-gnmi-watchdog"])
    return PARENTS


def validation_targets(archives, registered_debug, debug_enabled, validation_only_debug=()):
    from tools.bazel.ci import vs_probe_policy

    members = dict(archives)
    for name in validation_only_debug:
        runtime = family(name) + ".gz"
        if debug_enabled and runtime in archives:
            require(name.endswith("-dbg.gz"), "Expected a validation-only debug companion: " + name)
            members[name] = archives[runtime].removesuffix(".gz") + "-dbg.gz"
    for parent in validation_parents(archives):
        name = parent + ".gz"
        members.setdefault(name, f"//dockers/{parent}:{name}")
    families = {}
    for name, archive_label in members.items():
        image = family(name)
        variant = "debug" if name.endswith("-dbg.gz") else "runtime"
        require(archive_label.endswith(".gz"), f"{name}: expected an explicit OCI archive target")
        entry = families.setdefault(image, {"members": {}})
        entry["members"][variant] = (name, archive_label, archive_label.removesuffix(".gz"))

    for image, entry in families.items():
        entry["supports_debug"] = image + "-dbg.gz" in registered_debug or image + "-dbg.gz" in validation_only_debug
        with_debug = debug_enabled and entry["supports_debug"]
        require(set(entry["members"]) == ({"runtime", "debug"} if with_debug else {"runtime"}),
                f"{image}: VS batch differs from debug selection")
        entry["sources"] = vs_probe_policy.preparation_targets(image, with_debug)
        package = entry["members"]["runtime"][1].rsplit(":", 1)[0]
        if image in APT_REPORT_FAMILIES:
            for stage in entry["members"]:
                entry["sources"][stage + "-apt.json"] = f"{package}:{stage}_apt_selection"
        if image == "docker-orchagent":
            entry["sources"]["libteam-source-receipt.json"] = package + ":libteam_source_receipt"
        if image == "docker-dash-engine":
            entry["apt_lock"] = DASH_LOCK
    return families


def extra_targets(families):
    # The archives, layouts and test fixtures share one Bazel configuration and
    # one build. Some fixtures are external targets with apparent repo names.
    labels = vs_component_artifacts.targets(families)
    for entry in families.values():
        for _, archive, layout in entry["members"].values():
            labels.update((archive, layout))
        labels.update(entry["sources"].values())
        if "apt_lock" in entry:
            labels.add(entry["apt_lock"])
    return sorted(labels)


def configured_outputs(bazel, options, labels, events):
    # Build private owner fixtures as top-level targets. A filegroup wrapper
    # in this repository would create a cross-package visibility violation.
    # cquery reports canonical repository names and preserves TreeArtifact roots.
    external = {label for label in labels if label.startswith("@") and not label.startswith("@@")}
    canonical = {label: label for label in labels}
    if external:
        repositories = json.loads(subprocess.check_output([bazel, "mod", "dump_repo_mapping", ""], text=True))
        for label in external:
            repository, target = label[1:].split("//", 1)
            canonical[label] = "@@" + repositories[repository] + "//" + target
    # Source files use Bazel's null configuration. Keep them alongside the
    # selected top-level rule configuration, excluding test/exec transitions.
    query = ('let roots = set(' + ' '.join(sorted(set(labels))) +
             ') in config($roots, target) + kind("source file", $roots)')
    expression = 'str(target.label) + "\\t" + "\\t".join([f.path for f in target.files.to_list()])'
    result = subprocess.check_output(
        [bazel, "cquery", *options, query, "--output=starlark", "--starlark:expr=" + expression],
        text=True,
    )
    execution_root = execution_root_from_bep(events)
    def local_path(output):
        require(output and not Path(output).is_absolute() and ".." not in Path(output).parts,
                "unexpected Bazel output path: " + output)
        return (execution_root / output).resolve(strict=True)

    outputs = {}
    for line in result.splitlines():
        fields = line.split("\t")
        label = fields[0]
        require(len(fields) == 2, f"{label}: expected one configured output file or OCI directory")
        output = fields[1]
        if label.lstrip("@").startswith("//"):
            label = label.lstrip("@")
        path = local_path(output)
        require(label not in outputs or outputs[label] == path, "conflicting configured outputs: " + label)
        outputs[label] = path
    for requested, label in canonical.items():
        # cquery exposes the actual rule for an alias, which can even live in
        # a different external repository. Ask for that alias alone to bind
        # its unique output without guessing its target name or configuration.
        if label not in outputs:
            paths = subprocess.check_output(
                [bazel, "cquery", *options, f"config({requested}, target)", "--output=files"], text=True,
            ).splitlines()
            require(len(paths) == 1, requested + ": expected one configured alias output")
            outputs[label] = local_path(paths[0])
    return {key: outputs[label] for key, label in canonical.items()}


def copy_output(source, output):
    if output.exists() and source.samefile(output):
        return
    try:
        os.link(source.resolve(strict=True), output)
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EACCES, errno.EPERM, errno.EMLINK):
            raise
        shutil.copyfile(source, output)


def stage_archive(selected, output, producer, handoff):
    """Keep the installer archive's identity intact when publishing validation artifacts."""
    if handoff and direct_layout_for_archive(selected, handoff):
        # Linking target/<archive> here changes ctime and invalidates the current
        # boot handoff. Its producer output was copied or compared byte for byte.
        if selected.samefile(producer):
            shutil.copyfile(selected, output)
        else:
            copy_output(producer, output)
        digest = sha(selected)
        if direct_layout_for_archive(selected, handoff):
            return digest
        # A concurrent publisher replaced the selected file while staging it.
        output.unlink()
    copy_output(selected, output)
    return sha(output)


def layout_metadata(directory):
    def blob(descriptor):
        digest = descriptor["digest"]
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", digest), "invalid OCI blob path")
        return directory / "blobs" / "sha256" / digest[7:]

    def metadata(descriptor):
        data = blob(descriptor).read_bytes()
        require(len(data) == descriptor["size"] and "sha256:" + hashlib.sha256(data).hexdigest() == descriptor["digest"],
                "OCI metadata differs from its descriptor: " + descriptor["digest"])
        return json.loads(data)

    index = json.loads((directory / "index.json").read_bytes())
    manifest_descriptor, = index["manifests"]
    manifest = metadata(manifest_descriptor)
    return manifest_descriptor, manifest, metadata(manifest["config"]), [blob(item) for item in manifest["layers"]]


def parent_file_paths(families, paths):
    """Collect parent-owned files and each runtime child's declared inheritance checks."""
    required = {}
    for image, entry in families.items():
        policy = entry["sources"].get("installed-checks.json")
        if policy is None:
            continue
        specs = json.loads(paths[policy].read_bytes())["images"]
        runtime, = (spec for spec in specs if spec["name"] == image)
        required.setdefault(image, set()).update(runtime["files"])
        if runtime.get("inherit_files"):
            required.setdefault(runtime["parent"], set()).update(runtime["inherit_files"])
    return required


def parent_reference(image, config, files, required):
    """Project the actual parent layers and requested file metadata into the child bundles."""
    missing = required - files.keys()
    require(not missing, f"{image}: parent OCI image lacks required files: {sorted(missing)}")
    selected = required | (files.keys() & ACCOUNT_PATHS)
    return {"image": image, "diff_ids": config["rootfs"]["diff_ids"],
            "files": {path: files[path] for path in selected}}


def write_inventory(directory, variant, bundle, prefixes, *, account_layers, retain=False, static_i386=None):
    descriptor, manifest, config, layers = layout_metadata(directory)
    digests = tuple(layer["digest"] for layer in manifest["layers"])
    # The installer emits many siblings with identical immutable parent layers.
    # Start with the longest already-indexed parent and apply only the suffix.
    prefix = max((key for key in prefixes if digests[:len(key)] == key), key=len, default=())
    files = prefixes.get(prefix, {}).copy()
    for layer in layers[len(prefix):]:
        entries = oci_inventory.apply_layer(layer, files, static_i386=static_i386)
        for name in ACCOUNT_PATHS:
            item = entries.get(name, {})
            if item.get("kind") == "file":
                account_layers[name, item["sha256"]] = layer
    if retain:
        prefixes[digests] = files
    report = {"config": config, "config_digest": manifest["config"]["digest"], "manifest_digest": descriptor["digest"],
              "layers": manifest["layers"], "files": files}
    path = bundle / (variant + ".oci.json.gz")
    with path.open("wb") as raw, gzip.GzipFile(
            fileobj=raw, filename="", mode="wb", compresslevel=3, mtime=0) as stream:
        stream.write(json.dumps(report, sort_keys=True, separators=(",", ":")).encode())
    return path, manifest, config, files


@lru_cache(maxsize=4)
def redis_config(source_tar):
    """The private Redis probe uses just this file from the normalized parent TAR."""
    name = "run/redis/sonic-db/database_config.json"
    with tarfile.open(source_tar) as source:
        member, = [item for item in source if Path(item.name).as_posix() == name]
        require(member.isfile(), f"{source_tar}: expected regular {name}")
        return source.extractfile(member).read()


def stage_probe_fixtures(image, artifacts, bundle):
    from tools.bazel.ci.vs_standalone_probes import STANDALONE_IMAGES, SUPERVISED

    # Standalone checks use the owner records projected in *.owners.json.
    # P4RT reads the Redis configuration from its config-engine parent TAR.
    if image in STANDALONE_IMAGES:
        for name in ("base.source.tar", "config-engine.source.tar", "syncd.source.tar", "source-runtime.tar"):
            artifacts.pop(name, None)
    if image in SUPERVISED or image == "docker-hft":
        for name in ("service.files.tar", "watchdog.source.tar", "all-debug.tar", "hft.debug-tools.tar",
                     "hft.debug-accounts.tar"):
            artifacts.pop(name, None)
    elif image not in STANDALONE_IMAGES and image != "docker-sonic-p4rt":
        for name in ("config-engine-source.tar", "config-engine.source.tar"):
            source = artifacts.pop(name, None)
            if source is None:
                continue
            fixture = bundle / "redis-config-fixture.tar"
            if not fixture.exists():
                data = redis_config(source)
                item = tarfile.TarInfo("run/redis/sonic-db/database_config.json")
                item.size = len(data)
                with tarfile.open(fixture, "w") as target:
                    target.addfile(item, io.BytesIO(data))
            artifacts[fixture.name] = fixture
    return artifacts


@lru_cache(maxsize=128)
def account_bytes(layer, path):
    return file_bytes(layer, {path})[path]


def stage_accounts(bundle, image, variant, files, layers):
    if image not in GROUP_CHECKS and not (image == "docker-teamd" and variant == "parent"):
        return {}
    fixtures = {}
    paths = ACCOUNT_PATHS if image == "docker-sonic-otel" else ("etc/group",)
    for path in paths:
        # Read the effective member from the exact layer that supplied its
        # inventory entry. Shared parent account tables are tiny and cacheable.
        digest = files[path]["sha256"]
        output = bundle / (variant + "." + Path(path).name)
        output.write_bytes(account_bytes(layers[path, digest], path))
        fixtures[output.name] = digest
    return fixtures


def stage_parent(bundle, image, references, account_layers):
    parent = PARENT_IMAGES.get(image)
    if parent is None:
        return {}
    require(parent in references, f"{image}: missing configured VS parent {parent}")
    summary = bundle / "parent.json"
    summary.write_text(json.dumps(references[parent], sort_keys=True) + "\n")
    fixtures = {summary.name: sha(summary)}
    if image in FULL_PARENT_INVENTORY:
        # The parent bundle has already indexed the exact configured OCI
        # layers. Reuse its compact inventory for the child's overlay checks.
        source = bundle.parent / parent
        parent_manifest = json.loads((source / "bundle.json").read_bytes())
        filename = "runtime.oci.json.gz"
        copy_output(source / filename, bundle / "parent.oci.json.gz")
        fixtures["parent.oci.json.gz"] = parent_manifest["fixtures"][filename]
    fixtures.update(stage_accounts(bundle, image, "parent", references[parent]["files"], account_layers))
    return fixtures


def make_features(image, build_settings):
    """Record what Make requested so probes can compare it with the installed image."""
    if image not in MAKE_FEATURES:
        return {}
    name, flag = MAKE_FEATURES[image]
    value = build_settings.get(flag)
    require(value in ("true", "false"), f"missing Make-selected {flag} setting for {image}")
    return {name: value == "true"}


def defer_validation(args, archives, shared, native_layouts):
    """Bind later CI checks to the inputs selected by this installer invocation."""
    directory = args.validation_directory
    directory.mkdir(parents=True, exist_ok=True)
    plan = {
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "target_path": str(args.target_path), "architecture": args.architecture,
        "debug": args.validation_debug, "registered_debug": args.registered_debug,
        "validation_only_debug": args.validation_only_debug,
        "archives": archives, "build_settings": shared,
        "layouts": {name: sha(layout / "index.json") for name, layout in native_layouts.items()},
        "fallbacks": {name: sha(args.target_path / name) for name in archives if name not in native_layouts},
    }
    with NamedTemporaryFile("w", dir=directory, delete=False) as output:
        try:
            json.dump(plan, output)
            output.flush()
            Path(output.name).replace(directory / "pending.json")
        finally:
            Path(output.name).unlink(missing_ok=True)


def complete_validation(directory):
    """Materialize explicitly requested archive tests after sonic-vs.bin exists."""
    from tools.bazel import build_container_batch as batch, build_helpers

    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    pending = directory / "pending.json"
    if not pending.exists():
        # Archive-only batches already produced their validation bundles.
        selection = json.loads((directory / "selection.json").read_bytes())
        require(selection["revision"] == revision, "stale VS validation bundles")
        return
    plan = json.loads(pending.read_bytes())
    require(plan["revision"] == revision, "checkout changed after building the VS installer")
    args = argparse.Namespace(archive=plan["archives"], architecture=plan["architecture"],
                              target_path=Path(plan["target_path"]), validation_directory=directory,
                              validation_debug=plan["debug"], registered_debug=plan["registered_debug"],
                              validation_only_debug=plan["validation_only_debug"])
    families = validation_targets(args.archive, args.registered_debug, args.validation_debug == "y",
                                  args.validation_only_debug)
    labels = extra_targets(families)
    bazel = os.environ.get("BAZEL", "bazel")
    options = batch.build_options(plan["build_settings"], args.architecture)
    with TemporaryDirectory(prefix="vs-archive-checks-") as work:
        events = Path(work) / "build-events.json"
        subprocess.run([bazel, batch.EXPORT_POLICY, "build", *options,
                        "--build_event_json_file=" + str(events), *labels], check=True)
        paths = configured_outputs(bazel, options, labels, events)
    for entry in families.values():
        for name, _, layout_label in entry["members"].values():
            if name in plan["layouts"]:
                require(sha(paths[layout_label] / "index.json") == plan["layouts"][name],
                        f"{name}: validation layout differs from VS installer input")
            elif name in plan["fallbacks"]:
                require(sha(args.target_path / name) == plan["fallbacks"][name],
                        f"{name}: fallback archive changed after building the VS installer")
    # Preserve the explicit Syncd and Orchagent archive downloads that accompany the installer.
    for name in plan["layouts"]:
        if family(name) in ("docker-orchagent", "docker-syncd-vs"):
            build_helpers.export_archive(paths[args.archive[name]], args.target_path / name)
    write_bundles(args, families, paths, plan["build_settings"], native_archives=plan["layouts"])


def write_bundles(args, families, paths, build_settings, *, native_archives=()):
    from tools.bazel.ci import vs_probe_policy

    version = build_settings["//tools/bazel/oci:image_version"]
    destination = args.validation_directory
    destination.parent.mkdir(parents=True, exist_ok=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    with TemporaryDirectory(prefix=".vs-bundles-", dir=destination.parent) as work:
        staged = Path(work) / "containers"
        staged.mkdir()
        prefixes, references, account_layers = {}, {}, {}
        parents = validation_parents(args.archive)
        required_paths = parent_file_paths(families, paths)
        for image in [name for name in parents if name in families] + sorted(families.keys() - set(parents)):
            entry = families[image]
            bundle = staged / image
            bundle.mkdir()
            source_paths = {name: paths[label] for name, label in entry["sources"].items()}
            archive_specs = {}
            settings = make_features(image, build_settings)
            if "apt_lock" in entry:
                settings["apt_lock_sha256"] = sha(paths[entry["apt_lock"]])
                settings["apt_layers"] = {}
            fixtures = stage_parent(bundle, image, references, account_layers)
            static_i386 = static_i386_files(image)
            for variant in sorted(entry["members"], key=lambda name: name == "debug"):
                archive, label, layout_label = entry["members"][variant]
                layout_path = paths[layout_label]
                parent = image in parents and variant == "runtime"
                inventory, manifest, config, files = write_inventory(
                    layout_path, variant, bundle, prefixes, account_layers=account_layers,
                    retain=parent, static_i386=static_i386)
                fixtures.update(stage_accounts(bundle, image, variant, files, account_layers))
                if "apt_lock" in entry:
                    payload = source_paths["engine.runtime-apt.tar" if variant == "runtime" else "engine.debug-tools.tar"]
                    settings["apt_layers"][variant] = {"digest": "sha256:" + sha(payload), "size": payload.stat().st_size}
                if parent:
                    references[image] = parent_reference(image, config, files, required_paths.get(image, set()))
                # Use the installed fallback archive or the explicit CI export of the installed OCI layout.
                selected_archive = archive in args.archive and archive not in native_archives
                source = args.target_path / archive if selected_archive else paths[label]
                digest = stage_archive(source, bundle / archive, paths[label],
                                       os.environ.get("SONIC_VS_BOOT_HANDOFF") if selected_archive else None)
                archive_specs[variant] = {
                    "file": archive, "sha256": digest,
                    "config_digest": manifest["config"]["digest"],
                    "layers": manifest["layers"], "rootfs": config["rootfs"],
                }
                artifacts = vs_probe_policy.prepare(image, version, variant, layout_path, source_paths, bundle,
                                                   make_manifests=args.target_path / "bazel-manifests")
                fixtures_for_variant = stage_probe_fixtures(image, artifacts, bundle)
                for name, source in {**fixtures_for_variant, inventory.name: inventory}.items():
                    require(Path(name).name == name and name != "bundle.json" and name not in args.archive,
                            "invalid validation fixture name: " + name)
                    digest = sha(source)
                    if name in fixtures:
                        require(fixtures[name] == digest, f"{image}: inconsistent fixture {name}")
                    else:
                        copy_output(source, bundle / name)
                        fixtures[name] = digest
            (bundle / "bundle.json").write_text(json.dumps({
                "image": image, "revision": revision, "build_version": version, "architecture": args.architecture,
                "debug_enabled": args.validation_debug == "y", "supports_debug": entry["supports_debug"],
                "archives": archive_specs, "fixtures": fixtures, **settings,
            }, sort_keys=True) + "\n")
        components_dir = staged / "components"
        components_dir.mkdir()
        vs_component_artifacts.publish(components_dir, families, paths, revision, args.architecture, build_settings)
        (staged / "selection.json").write_text(json.dumps({
            "revision": revision, "build_version": version, "architecture": args.architecture,
            "debug_enabled": args.validation_debug == "y",
            "installer_archives": sorted(args.archive),
            "components": sorted(vs_component_artifacts.selected(families)),
            "auxiliary_parents": list(parents),
            "registered_debug": sorted(set(args.registered_debug)),
            "validation_only_debug": sorted(set(args.validation_only_debug)),
        }, sort_keys=True) + "\n")
        # A Make retry gets a complete replacement, including removal of any
        # debug bundles from an earlier attempt in this checkout.
        if destination.exists():
            destination.rename(Path(work) / "previous")
        staged.rename(destination)


def matrix(directory, debug_layer):
    # Use Make's selected archive list, including expected companion variants.
    # Losing a bundle or manifest member on disk must not shrink the job matrix.
    selection = json.loads((directory / "selection.json").read_bytes())
    installer = selection["installer_archives"]
    expected = {family(name) for name in installer} | set(validation_parents(installer))
    require(selection["debug_enabled"] == (debug_layer == "y"), "Make and workflow debug settings differ")
    require({p.name for p in directory.iterdir() if p.is_dir() and p.name != "components"} == expected,
            "validation bundle list differs from the VS build")
    output = []
    for image in sorted(expected):
        bundle = json.loads((directory / image / "bundle.json").read_bytes())
        variants = {"runtime"}
        if debug_layer == "y" and image + "-dbg.gz" in selection["registered_debug"] + selection["validation_only_debug"]:
            variants.add("debug")
        require(set(bundle["archives"]) == variants, f"{image}: missing selected archive during publication")
        output.append({"image": image})
    return {"include": output}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    complete = commands.add_parser("complete")
    complete.add_argument("--directory", type=Path, required=True)
    matrix_parser = commands.add_parser("matrix")
    matrix_parser.add_argument("--directory", type=Path, required=True)
    matrix_parser.add_argument("--debug-layer", required=True, choices=("y", "n"))
    args = parser.parse_args()
    if args.command == "complete":
        complete_validation(args.directory)
    else:
        print(json.dumps(matrix(args.directory, args.debug_layer), separators=(",", ":")))
