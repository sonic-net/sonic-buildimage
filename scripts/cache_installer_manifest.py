#!/usr/bin/env python3
"""Inventory installer payloads without executing the installer or mounting disks."""

import argparse
from contextlib import nullcontext
import gzip
import hashlib
import io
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

from cache_docker_manifest import (
    CHECKSUMS, STATUS, DockerStore, REPOSITORIES, reference_member,
)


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
        self.start = source.tell()
        self.size = size
        self.position = 0

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        position = (offset if whence == 0 else
                    self.position + offset if whence == 1 else self.size + offset)
        if not 0 <= position <= self.size:
            raise ValueError("Seek outside ONIE payload")
        self.position = position
        return position

    def read(self, size=-1):
        remaining = self.size - self.position
        if size < 0:
            size = remaining
        self.source.seek(self.start + self.position)
        data = self.source.read(min(size, remaining))
        self.position += len(data)
        return data


class PrefixReader:
    def __init__(self, prefix, source):
        self.prefix = io.BytesIO(prefix)
        self.source = source

    def read(self, size=-1):
        prefix = self.prefix.read(size)
        if size < 0:
            return prefix + self.source.read()
        return prefix + self.source.read(size - len(prefix))


class MemberInspectionError(ValueError):
    pass


def canonicalize_hardlinks(entries, prefix):
    headers = {
        key: value for key, value in entries.items()
        if key.startswith(prefix) and "!/" not in key[len(prefix):]
        and isinstance(value, dict) and value.get("type") in ("0", "\0", "1", "2")
    }
    groups = {}
    for key, value in headers.items():
        if value["type"] != "1":
            continue
        target, seen = key, set()
        while headers[target]["type"] == "1":
            if target in seen:
                raise ValueError(f"Tar hardlink cycle: {key}")
            seen.add(target)
            target = prefix + member_path(headers[target]["link"])
            if target not in headers:
                raise ValueError(f"Missing tar hardlink target: {key}")
        groups.setdefault(target, set()).update((target, key))
    for target, members in groups.items():
        metadata = {k: v for k, v in headers[target].items()
                    if k not in ("type", "link")}
        for key in members:
            candidate = {k: v for k, v in headers[key].items()
                         if k not in ("type", "link")}
            if candidate != metadata:
                raise ValueError(f"Inconsistent tar hardlink metadata: {key}")
        formats = set()
        for key in members:
            name = key[len(prefix):]
            formats.add(
                "tar" if name.endswith((".tar", ".tar.gz", ".tgz")) else
                "zip" if name.endswith((".zip", ".whl")) else
                "squashfs" if name.endswith(".squashfs") else
                "gzip" if name.endswith(".gz") else "raw"
            )
        kind = "2" if headers[target]["type"] == "2" else "0"
        link = headers[target]["link"] if kind == "2" else ""
        if kind == "0" and len(formats) != 1:
            raise ValueError(f"Ambiguous hardlinked archive formats: {target}")
        content = {
            suffix: entries[target + suffix]
            for suffix in ("#format", "#content") if target + suffix in entries
        }
        if content.get("#format") in ("tar", "gzip+tar", "zip", "squashfs"):
            content.update({
                key[len(target):]: value for key, value in entries.items()
                if key.startswith(target + "!/")
            })
        for key in members:
            entries[key] = dict(metadata, type=kind, link=link)
            for suffix, value in content.items():
                if suffix.endswith("#hardlinks") and isinstance(value, list):
                    value = [
                        key + path[len(target):]
                        if path.startswith(target + "!/") else path
                        for path in value
                    ]
                entries[key + suffix] = value
            entries[key + "#hardlinks"] = sorted(members)


class Inventory:
    def __init__(self, work):
        self.work = Path(work)
        self.entries = {}
        self.diagnostics = {}

    def add(self, key, value):
        if key in self.entries:
            raise ValueError(f"Duplicate installer member: {key}")
        self.entries[key] = value

    def stream(self, stream, name, key, depth=0):
        try:
            self._stream(stream, name, key, depth)
        except MemberInspectionError:
            raise
        except Exception as error:
            detail = str(error)
            if isinstance(error, subprocess.CalledProcessError) and error.stderr:
                detail += ": " + (
                    error.stderr.decode(errors="replace")
                    if isinstance(error.stderr, bytes) else error.stderr
                )
            raise MemberInspectionError(
                f"Cannot inspect installer member {key!r}: {detail}"
            ) from error

    def _stream(self, stream, name, key, depth):
        if depth > 32:
            raise ValueError("Installer archive nesting exceeds 32 levels")
        try:
            seekable = stream.seekable()
        except (AttributeError, OSError):
            seekable = False
        if seekable:
            position = stream.tell()
            header = stream.read(512)
            stream.seek(position)
        else:
            header = stream.read(512)
            stream = PrefixReader(header, stream)
        is_gzip = header.startswith(b"\x1f\x8b")
        is_tar = header[257:263] in (b"ustar\0", b"ustar ")
        is_zip = header.startswith((b"PK\x03\x04", b"PK\x05\x06"))
        if name.endswith((".tar", ".tar.gz", ".tgz")) and (is_gzip or is_tar):
            self.add(key + "#format", "gzip+tar" if is_gzip else "tar")
            references = {} if PurePosixPath(name).name == "dockerfs.tar.gz" else None
            decoded = gzip.GzipFile(fileobj=stream) if is_gzip else nullcontext(stream)
            with decoded as payload:
                with tarfile.open(fileobj=payload, mode="r|") as archive:
                    self.tar(archive, key + "!/", depth + 1, references)
            if references is not None and REPOSITORIES in references:
                prefix = key + "!/"
                store = DockerStore(self.entries, references, prefix)
                normalized = store.canonicalize()
                for member in [k for k in self.entries if k.startswith(prefix)]:
                    del self.entries[member]
                for member, value in normalized.items():
                    self.add(member, value)
                self.diagnostics[key] = store.diagnostics()
        elif ((name.endswith((".zip", ".whl")) and is_zip)
              or (name.endswith(".squashfs") and header.startswith(b"hsqs"))):
            self.add(key + "#format",
                     "squashfs" if name.endswith(".squashfs") else "zip")
            # ZIP central directories and squashfs both require seekable input.
            with tempfile.TemporaryDirectory(dir=self.work) as temporary:
                payload = stream
                if name.endswith(".squashfs") or not seekable:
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
        elif name.endswith(".gz") and is_gzip:
            self.add(key + "#format", "gzip")
            with gzip.GzipFile(fileobj=stream) as source:
                self.add(key + "#content", digest(source))
        else:
            self.add(key + "#format", "raw")
            self.add(key + "#content", digest(stream))

    def tar(self, archive, prefix="", depth=0, references=None):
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
                "pax": {
                    k: v for k, v in item.pax_headers.items()
                    if k not in ("mtime", "atime", "ctime", "path",
                                 "linkpath", "size")
                },
            })
            if item.isfile():
                with archive.extractfile(item) as source:
                    if references is not None and reference_member(path):
                        limit = (item.size if (
                            CHECKSUMS.fullmatch(path) or STATUS.fullmatch(path)
                        ) else 1024 * 1024)
                        data = source.read(limit + 1)
                        if len(data) > limit:
                            raise ValueError(f"Oversized Docker reference: {key}")
                        references[path] = data.decode()
                        self.stream(io.BytesIO(data), path, key, depth)
                    else:
                        self.stream(source, path, key, depth)
        # Consume gzip/ZIP checksums too, without accepting a hidden second tar.
        while True:
            padding = archive.fileobj.read(1024 * 1024)
            if not padding:
                break
            if padding.strip(b"\0"):
                raise ValueError("Nonzero data after end of tar archive")
        canonicalize_hardlinks(self.entries, prefix)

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
            # ONIE mandates this format checksum; artifact integrity uses SHA256.
            # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
            checksum = hashlib.sha1(usedforsecurity=False)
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
            with tarfile.open(fileobj=PayloadReader(source, size), mode="r:") as archive:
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
        if inventory.diagnostics:
            args.output.with_suffix(".references.json").write_text(
                json.dumps(inventory.diagnostics, sort_keys=True)
            )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        if error.stderr:
            sys.stderr.write(error.stderr.decode(errors="replace")
                             if isinstance(error.stderr, bytes) else error.stderr)
        raise
