"""Pin independent equivalence jobs to the same registry image contents."""

import argparse
import json
from pathlib import Path
import re
import subprocess

from cache_equivalence_artifacts import digest, identity, verified_manifest


DISTROS = ("bookworm", "trixie")
SHA256 = re.compile(r"sha256:[0-9a-f]{64}")


def run(*command):
    return subprocess.check_output(command, text=True).strip()


def read_lock(path, expected):
    lock = json.loads(path.read_text())
    if lock["identity"] != expected or set(lock["slaves"]) != set(DISTROS):
        raise ValueError("Slave lock source/platform/architecture does not match")
    for distro, slave in lock["slaves"].items():
        if not re.fullmatch(
            rf"sonic-slave-{distro}(?:-march-[a-z0-9]+)?:[0-9a-f]{{11}}",
            slave["image"],
        ):
            raise ValueError(f"Invalid slave image tag for {distro}")
        repository, digest = slave["reference"].rsplit("@", 1)
        if (not SHA256.fullmatch(digest)
                or not SHA256.fullmatch(slave["image_id"])
                or repository.rsplit("/", 1)[-1] != slave["image"].split(":")[0]):
            raise ValueError(f"Invalid immutable slave reference for {distro}")
    return lock


def inspect(image):
    return json.loads(run("docker", "image", "inspect", image))[0]


def check(lock, diagnostics=None):
    for distro, slave in lock["slaves"].items():
        actual = inspect(slave["image"])["Id"]
        if actual != slave["image_id"]:
            raise ValueError(
                f"Slave image changed: {slave['image']}: "
                f"expected {slave['image_id']}, got {actual}"
            )
        if diagnostics is not None and "inputs" in slave:
            directory = diagnostics / f"sonic-slave-{distro}"
            inputs = {
                str(path.relative_to(directory)): digest(path)
                for path in directory.rglob("*")
                if path.is_file() and path.name != "image-id.txt"
            }
            if inputs != slave["inputs"]:
                raise ValueError(f"Generated inputs differ from reused B/C: {distro}")


def prepare(args):
    expected = identity(args)
    lock = read_lock(args.lock, expected) if args.lock else {
        "identity": expected, "slaves": {},
    }
    for distro in DISTROS:
        output = run(
            "make", "-s", "-f", "Makefile.work", "showtag",
            f"PLATFORM={args.platform}", f"PLATFORM_ARCH={args.arch}",
            f"BLDENV={distro}",
        )
        tags = re.findall(
            rf"^sonic-slave-{distro}(?:-march-[a-z0-9]+)?:[0-9a-f]{{11}}$",
            output, re.MULTILINE,
        )
        if not tags:
            raise ValueError(f"Make did not compute a slave tag for {distro}")
        image = tags[-1]
        if args.lock:
            slave = lock["slaves"][distro]
            if slave["image"] != image:
                raise ValueError(f"Computed tag differs from slave lock: {image}")
            reference = slave["reference"]
        else:
            reference = f"{args.registry}/{image}"
        subprocess.run(["docker", "pull", reference], check=True)
        metadata = inspect(reference)
        if args.lock:
            if metadata["Id"] != slave["image_id"]:
                raise ValueError(f"Pulled slave identity differs for {distro}")
        else:
            repository = reference.rsplit(":", 1)[0]
            digests = [
                value.rsplit("@", 1)[1]
                for value in metadata["RepoDigests"]
                if value.rsplit("@", 1)[0].replace(":443/", "/")
                == repository.replace(":443/", "/")
            ]
            if len(set(digests)) != 1 or not SHA256.fullmatch(digests[0]):
                raise ValueError(f"No unambiguous registry digest for {image}")
            lock["slaves"][distro] = {
                "image": image,
                "reference": f"{repository}@{digests[0]}",
                "image_id": metadata["Id"],
            }
        # Tag the inspected content ID, not a mutable remote/local tag.
        subprocess.run(["docker", "tag", metadata["Id"], image], check=True)
        # Pre-tagging bypasses Make's pull hook; retain its version collection
        # with the original source's complete Make environment, even in recovery.
        subprocess.run(
            [
                "make", "-s", "-f", "Makefile.work", "-f", "-",
                "cache-equivalence-collect",
                f"PLATFORM={args.platform}", f"PLATFORM_ARCH={args.arch}",
                f"BLDENV={distro}",
            ],
            input=".PHONY: cache-equivalence-collect\n"
                  "cache-equivalence-collect:\n\t$(COLLECT_DOCKER)\n",
            text=True, check=True,
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(lock, indent=2) + "\n")
    check(read_lock(args.output, expected))


def reuse_lock(args):
    expected = identity(args)
    b = verified_manifest(args.tree_b, expected)
    c = verified_manifest(args.tree_c, expected)
    if b["provenance"] != c["provenance"]:
        raise ValueError("Reused B/C provenance differs")
    if b["cache_hits"] or not c["cache_hits"]:
        raise ValueError("Expected independent fresh B and cache-restoring C")
    slaves = json.loads(args.images.read_text())
    if set(slaves) != set(DISTROS):
        raise ValueError("Supply both immutable registry image references")
    for distro in DISTROS:
        slaves[distro]["image_id"] = b["provenance"]["slaves"][distro]["image_id"]
        slaves[distro]["inputs"] = b["provenance"]["slaves"][distro]["inputs"]
    lock = {"identity": expected, "slaves": slaves}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(lock, indent=2) + "\n")
    read_lock(args.output, expected)
    print("Reused B/C integrity, source, generated inputs and image IDs match")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "check", "reuse-lock"):
        command = commands.add_parser(name)
        for option in ("source", "platform", "arch"):
            command.add_argument(f"--{option}", required=True)
        if name == "prepare":
            command.add_argument("--lock", type=Path)
            command.add_argument(
                "--registry", default="sonicdev-microsoft.azurecr.io:443",
            )
        if name == "check":
            command.add_argument("--lock", type=Path, required=True)
            command.add_argument("--diagnostics", type=Path)
        else:
            command.add_argument("--output", type=Path, required=True)
        if name == "reuse-lock":
            for option in ("tree-b", "tree-c", "images"):
                command.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "check":
            check(read_lock(args.lock, identity(args)), args.diagnostics)
        else:
            (prepare if args.command == "prepare" else reuse_lock)(args)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
