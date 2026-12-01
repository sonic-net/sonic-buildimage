"""Publish disk metadata from the same host and container inputs as the VS installer."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def layouts_for_disk(store, execroot):
    layouts = {}
    for relative_path, tags in store["images"]:
        # The Docker store can give one image multiple tags and registry aliases.
        repository = tags.split(",")[0].rsplit(":", 1)[0]
        if repository in layouts:
            raise ValueError(f"duplicate installed repository {repository}")
        layouts[repository] = str((execroot / relative_path).resolve(strict=True))
    return layouts


def write_sbom(args, products, layouts):
    # Static analysis and PTF also produce Make artifacts in target/. The disk
    # inventory must contain only artifacts installed by this Bazel configuration.
    with tempfile.TemporaryDirectory(prefix="vs-sbom-") as work:
        work = Path(work)
        target = work / "target"
        target.mkdir()
        # Scan the shared host and OCI inputs once. Bind provenance separately
        # to each published file after its inventory has its final path.
        primary = args.disk.name
        inventory = work / "oci-layouts.json"
        inventory.write_text(json.dumps(layouts))
        subprocess.run([args.unsquashfs, "-no-progress", "-no-xattrs", "-d",
                        str(work / "fsroot-vs"), args.squashfs], check=True)
        env = dict(os.environ, ENABLE_SBOM="y", TARGET_PATH=str(target), TARGET_MACHINE="vs",
                   CONFIGURED_ARCH="amd64", CONFIGURED_PLATFORM="vs", SBOM_TARGET_ARTIFACT=primary,
                   SBOM_BAZEL_TARGET=args.bazel_target, SBOM_INSTALLER_DEBS="", SBOM_INSTALLER_WHEELS="",
                   BUILD_WITH_BAZEL_WHEN_AVAILABLE="n")
        subprocess.run(["scripts/build_sbom.sh", "--oci-layouts", str(inventory)], env=env, check=True)
        suffixes = [".cdx.json"]
        if env.get("SBOM_FORMAT", "").lower() in ("both", "spdx"):
            suffixes.append(".spdx.json")
        for disk, label in products:
            for suffix in suffixes:
                shutil.copyfile(target / (primary + suffix), disk.with_name(disk.name + suffix))
            env["SBOM_BAZEL_TARGET"] = label
            env["SBOM_TARGET_ARTIFACT"] = disk.name
            subprocess.run([sys.executable, "scripts/sbom_emit_provenance.py", "--bin", disk],
                           env=env, check=True)
            evidence = json.loads(disk.with_name(disk.name + ".intoto.json").read_text())
            digest = hashlib.sha256()
            with disk.open("rb") as data:
                for block in iter(lambda: data.read(8 * 1024 * 1024), b""):
                    digest.update(block)
            if evidence["subject"] != [{"name": disk.name, "digest": {"sha256": digest.hexdigest()}}]:
                raise ValueError(f"provenance does not identify {disk.name}")



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", type=Path, required=True)
    parser.add_argument("--companion", nargs=2, metavar=("FILE", "BAZEL_TARGET"),
                        help="another published artifact built from the same installation inputs")
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--execroot", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--bazel-target", required=True)
    parser.add_argument("--squashfs", type=Path, required=True)
    parser.add_argument("--unsquashfs", type=Path, required=True)
    args = parser.parse_args()
    store = json.loads(args.store.read_text())
    catalog = json.loads(args.catalog.read_text())["containers"]
    layouts = layouts_for_disk(store, args.execroot)
    archives = []
    for name in layouts:
        entry = catalog.get(name.removesuffix("-dbg"))
        if entry and not entry["local_package"]:
            archives.append(f"target/{name}.gz\n")
    products = [(args.disk, args.bazel_target)]
    if args.companion:
        products.append((Path(args.companion[0]), args.companion[1]))
    for disk, _ in products:
        disk.with_name(disk.name + ".dockers").write_text("".join(sorted(archives)))
        # The snapshot-update pipeline may have staged an earlier Make installer.
        for suffix in (".cdx.json", ".spdx.json", ".intoto.json"):
            disk.with_name(disk.name + suffix).unlink(missing_ok=True)
    if os.environ.get("ENABLE_SBOM") == "y":
        write_sbom(args, products, layouts)


if __name__ == "__main__":
    main()
