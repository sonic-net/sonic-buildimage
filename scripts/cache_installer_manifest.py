#!/usr/bin/env python3
"""Inventory installer payloads without executing the installer or mounting disks."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile


def member_path(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\n" in name:
        raise ValueError(f"Unsafe archive member: {name!r}")
    return str(path)


def digest(stream):
    value = hashlib.sha256()
    while True:
        data = stream.read(1024 * 1024)
        if not data:
            return value.hexdigest()
        value.update(data)


class PayloadReader:
    def __init__(self, source, size):
        self.source = source
        self.remaining = size

    def read(self, size):
        data = self.source.read(min(size, self.remaining))
        self.remaining -= len(data)
        return data


class Inventory:
    def __init__(self, work):
        self.work = Path(work)
        self.entries = {}

    def add(self, key, value):
        if key in self.entries:
            raise ValueError(f"Duplicate installer member: {key}")
        self.entries[key] = value

    def stream(self, stream, name, key, depth=0):
        if depth > 32:
            raise ValueError("Installer archive nesting exceeds 32 levels")
        if name.endswith((".tar", ".tar.gz", ".tgz")):
            with tarfile.open(fileobj=stream, mode="r|*") as archive:
                self.tar(archive, key + "!/", depth + 1)
        elif name.endswith((".zip", ".whl", ".squashfs")):
            # ZIP central directories and squashfs both require seekable input.
            with tempfile.TemporaryDirectory(dir=self.work) as temporary:
                payload = Path(temporary) / "payload"
                with payload.open("wb") as target:
                    shutil.copyfileobj(stream, target, 1024 * 1024)
                if name.endswith(".squashfs"):
                    self.squashfs(payload, Path(temporary) / "root", key + "!/")
                else:
                    with zipfile.ZipFile(payload) as archive:
                        for item in archive.infolist():
                            path = member_path(item.filename)
                            item_key = key + "!/" + path
                            mode = item.external_attr >> 16
                            self.add(item_key, {
                                "mode": mode,
                                "directory": item.is_dir(),
                            })
                            if not item.is_dir():
                                with archive.open(item) as source:
                                    self.stream(source, path, item_key, depth + 1)
        elif name.endswith(".gz"):
            with gzip.GzipFile(fileobj=stream) as source:
                self.add(key + "#content", digest(source))
        else:
            self.add(key + "#content", digest(stream))

    def tar(self, archive, prefix="", depth=0):
        for item in archive:
            path = member_path(item.name)
            key = prefix + path
            self.add(key, {
                "type": item.type.decode("ascii"),
                "mode": item.mode,
                "uid": item.uid,
                "gid": item.gid,
                "uname": item.uname,
                "gname": item.gname,
                "link": item.linkname,
                "device": [item.devmajor, item.devminor],
                "xattrs": {
                    k: v for k, v in item.pax_headers.items()
                    if k.startswith(("SCHILY.xattr.", "SCHILY.acl."))
                },
            })
            if item.isfile():
                with archive.extractfile(item) as source:
                    self.stream(source, path, key, depth)
        # Consume gzip/ZIP checksums too, without accepting a hidden second tar.
        while True:
            padding = archive.fileobj.read(1024 * 1024)
            if not padding:
                break
            if padding.strip(b"\0"):
                raise ValueError("Nonzero data after end of tar archive")

    def squashfs(self, image, root, prefix="", offset=0):
        options = ["-o", str(offset)]
        listing = subprocess.run(
            ["unsquashfs", "-lln", *options, "-d", str(root), str(image)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True,
        ).stdout
        subprocess.run(
            ["unsquashfs", "-no-progress", "-processors", "2",
             *options, "-d", str(root), str(image)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        count = 0
        hardlinks = {}
        for line in listing.splitlines():
            match = re.match(
                r"^(\S+\s+\S+)\s+(.+?)\s+\d{4}-\d\d-\d\d "
                r"\d\d:\d\d(?::\d\d)?\s+(.+)$", line,
            )
            if not match:
                continue
            metadata, size, name = match.groups()
            link = ""
            if metadata.startswith("l"):
                name, link = name.split(" -> ", 1)
            if name == str(root):
                relative = "."
            elif name.startswith(str(root) + "/"):
                relative = member_path(name[len(str(root)) + 1:])
            else:
                raise ValueError(f"Unexpected squashfs listing path: {name}")
            key = prefix + relative
            value = {"metadata": " ".join(metadata.split()), "link": link}
            if metadata.startswith(("b", "c")):
                value["device"] = size
            self.add(key, value)
            path = root / relative
            self.add(key + "#xattrs", {
                attr: os.getxattr(path, attr, follow_symlinks=False).hex()
                for attr in os.listxattr(path, follow_symlinks=False)
            })
            if metadata.startswith("d"):
                path.chmod(path.stat().st_mode | 0o700)
            elif metadata.startswith("-"):
                path.chmod(path.stat().st_mode | 0o600)
            if metadata.startswith("-"):
                if not path.resolve().is_relative_to(root.resolve()):
                    raise ValueError(f"Squashfs path escapes extraction: {relative}")
                inode = path.stat()
                if inode.st_nlink > 1:
                    hardlinks.setdefault(inode.st_ino, []).append(key)
                with path.open("rb") as source:
                    self.stream(source, relative, key)
                count += 1
        for paths in hardlinks.values():
            for key in paths:
                self.add(key + "#hardlinks", sorted(paths))
        if not count:
            raise ValueError("No regular files inventoried from squashfs")

    def onie(self, image):
        with image.open("rb") as source:
            header = bytearray()
            while len(header) <= 65536:
                line = source.readline(65537 - len(header))
                header.extend(line)
                if line == b"exit_marker\n":
                    break
                if not line:
                    raise ValueError("ONIE exit_marker is missing")
            else:
                raise ValueError("ONIE header exceeds 64 KiB")
            size_match = re.search(rb"^payload_image_size=(\d+)$", header, re.M)
            sha_match = re.search(rb"^payload_sha1=([0-9a-f]{40})$", header, re.M)
            if not size_match or not sha_match:
                raise ValueError("ONIE payload size/checksum is missing")
            offset = source.tell()
            size = int(size_match[1])
            if size <= 0 or offset + size > image.stat().st_size:
                raise ValueError("ONIE payload is truncated")
            checksum = hashlib.sha1()
            remaining = size
            while remaining:
                data = source.read(min(remaining, 1024 * 1024))
                if not data:
                    raise ValueError("ONIE payload is truncated")
                checksum.update(data)
                remaining -= len(data)
            if checksum.hexdigest() != sha_match[1].decode():
                raise ValueError("ONIE payload checksum mismatch")
            # Only the two fields derived from payload bytes are cosmetic.
            normalized = re.sub(
                rb"^(payload_image_size|payload_sha1)=.*$",
                rb"\1=<payload>", bytes(header), flags=re.M,
            )
            self.add("@header", hashlib.sha256(normalized).hexdigest())
            self.add("@trailer", digest(source))
            source.seek(offset)
            with tarfile.open(fileobj=PayloadReader(source, size), mode="r|") as archive:
                self.tar(archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("format", choices=("onie", "squashfs", "diff"))
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--work", type=Path)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--details", type=Path)
    args = parser.parse_args()
    if args.format == "diff":
        left = json.loads(args.input.read_text())
        right = json.loads(args.output.read_text())
        # Encode member names so baseline token delimiters cannot merge paths.
        differences = [
            key for key in sorted(left.keys() | right.keys())
            if key not in left or key not in right or left[key] != right[key]
        ]
        if args.details:
            args.details.write_text(json.dumps(differences, indent=2))
        for key in differences:
            print("member:" + hashlib.sha256(key.encode()).hexdigest())
        return
    with tempfile.TemporaryDirectory(dir=args.work) as work:
        inventory = Inventory(work)
        if args.format == "onie":
            inventory.onie(args.input)
        else:
            inventory.squashfs(
                args.input, Path(work) / "root", offset=args.offset,
            )
        args.output.write_text(json.dumps(inventory.entries, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        if error.stderr:
            sys.stderr.write(error.stderr.decode(errors="replace")
                             if isinstance(error.stderr, bytes) else error.stderr)
        raise
