"""Transfer only comparator inputs, with integrity and build-provenance checks."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def comparison_input(path):
    return (
        path.suffix in (".deb", ".udeb", ".whl")
        or (path.name.endswith(".gz") and any(
            part.startswith("docker") for part in path.parts
        ))
        or (len(path.parts) <= 2 and path.name.startswith("sonic-")
            and path.name.endswith((".img.gz", ".bin")))
    )


def identity(args):
    return {name: getattr(args, name) for name in ("source", "platform", "arch")}


def pack(args):
    target = args.target.resolve()
    installer = args.installer.resolve()
    if not installer.is_file() or installer.stat().st_size == 0:
        raise ValueError("Installer is missing or empty")
    files = sorted(
        path for path in target.rglob("*")
        if not path.is_symlink() and path.is_file()
        and comparison_input(path.relative_to(target))
    )
    if installer not in files:
        raise ValueError("Installer is not a comparison input")
    provenance = identity(args)
    provenance["slaves"] = {}
    for distro in ("bookworm", "trixie"):
        directory = args.diagnostics / f"sonic-slave-{distro}"
        image_id = (directory / "image-id.txt").read_text().strip()
        if not image_id.startswith("sha256:"):
            raise ValueError(f"Missing immutable image identity for {distro}")
        provenance["slaves"][distro] = {
            "image_id": image_id,
            "inputs": {
                str(path.relative_to(directory)): digest(path)
                for path in sorted(directory.rglob("*"))
                if path.is_file() and path.name != "image-id.txt"
            },
        }
    manifest = {"provenance": provenance, "files": {}}
    for path in files:
        relative = path.relative_to(target)
        destination = args.output / "target" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(path, destination)
        except OSError:
            shutil.copyfile(path, destination)
        manifest["files"][str(relative)] = digest(destination)
    hits = args.diagnostics / "cache-hits.txt"
    manifest["cache_hits"] = hits.is_file() and hits.stat().st_size > 0
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def verified_manifest(tree, expected):
    manifest = json.loads((tree / "manifest.json").read_text())
    if any(manifest["provenance"][name] != value
           for name, value in expected.items()):
        raise ValueError(f"Wrong source/platform/architecture in {tree}")
    actual = {
        str(path.relative_to(tree / "target")): digest(path)
        for path in (tree / "target").rglob("*") if path.is_file()
    }
    if not actual or actual != manifest["files"]:
        raise ValueError(f"Transferred comparison inputs are incomplete or corrupt: {tree}")
    return manifest


def verify(args):
    reference = None
    for index, tree in enumerate(args.trees):
        manifest = verified_manifest(tree, identity(args))
        provenance = manifest["provenance"]
        if reference is not None and provenance != reference:
            raise ValueError(f"Build inputs or slave image identities differ in {tree}")
        reference = provenance
        if index == 2 and not manifest["cache_hits"]:
            raise ValueError("Build C has no cache-hit evidence")
    print("A/B/C integrity, source, generated slave inputs and image identities match")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("pack", "verify"):
        command = subparsers.add_parser(name)
        for option in ("source", "platform", "arch"):
            command.add_argument(f"--{option}", required=True)
        if name == "pack":
            for option in ("target", "output", "diagnostics", "installer"):
                command.add_argument(f"--{option}", required=True, type=Path)
        else:
            command.add_argument("--trees", nargs=3, required=True, type=Path)
    args = parser.parse_args()
    try:
        (pack if args.command == "pack" else verify)(args)
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
