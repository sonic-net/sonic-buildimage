#!/usr/bin/env python3
"""Canonicalize validated Docker overlay2 references without hiding layer data."""

import copy
import hashlib
import json
from pathlib import PurePosixPath
import re
from urllib.parse import quote


STORE = "image/overlay2/"
CONFIG = STORE + "imagedb/content/sha256/"
LAYERS = STORE + "layerdb/sha256/"
REPOSITORIES = STORE + "repositories.json"
CHECKSUMS = re.compile(
    r"^overlay2/([0-9a-f]{64})/diff/var/lib/dpkg/info/[^/]+\.md5sums$"
)
STATUS = re.compile(
    r"^overlay2/([0-9a-f]{64})/diff/var/lib/dpkg/status(?:-old)?$"
)


def reference_member(path):
    parts = path.split("/")
    return (
        path.startswith(STORE) and not path.endswith("tar-split.json.gz")
    ) or bool(
        CHECKSUMS.fullmatch(path) or STATUS.fullmatch(path)
    ) or (
        len(parts) == 3 and parts[0] == "overlay2"
        and parts[2] in ("link", "lower")
    )


def value_digest(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    ).encode()).hexdigest()


def json_members(value, key):
    if isinstance(value, dict):
        yield key + "#type", "object"
        for name, child in sorted(value.items()):
            escaped = name.replace("~", "~0").replace("/", "~1")
            yield from json_members(child, key + "/" + escaped)
    elif isinstance(value, list):
        yield key + "#type", "array"
        yield key + "#length", len(value)
        for index, child in enumerate(value):
            yield from json_members(child, key + "/" + str(index))
    else:
        yield key, value_digest(value)


class DockerStore:
    def __init__(self, entries, references, prefix):
        self.entries = entries
        self.references = references
        self.prefix = prefix
        self.images = {}
        self.chains = {}
        self.caches = {}
        self.links = {}
        self.roles = {}
        self.configs = {}
        self.json = {}
        self.checksum_manifests = {}
        self.removed_documentation_checksums = set()
        self.status_manifests = {}
        self.work_names = {}
        self.redundant_copyups = {}
        self.prepare()
        self.prepare_checksums()
        self.prepare_status()
        self.prepare_work_names()
        self.prepare_copyups()

    def read(self, path):
        if path not in self.references:
            raise ValueError(f"Missing Docker reference: {self.prefix}{path}")
        return self.references[path]

    @staticmethod
    def alias(mapping, identity, role):
        mapping.setdefault(identity, set()).add(role)

    def prepare(self):
        repositories = json.loads(self.read(REPOSITORIES))
        normalized = copy.deepcopy(repositories)
        for repository, tags in repositories["Repositories"].items():
            for tag, image in tags.items():
                if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
                    raise ValueError(f"Invalid Docker image reference: {image!r}")
                identity = image.removeprefix("sha256:")
                role = quote(repository, safe="") + ":" + quote(tag, safe="")
                self.alias(self.images, identity, role)
                normalized["Repositories"][repository][tag] = "@images/" + role
        self.json[REPOSITORIES] = normalized
        for identity, roles in self.images.items():
            path = CONFIG + identity
            raw = self.read(path)
            if hashlib.sha256(raw.encode()).hexdigest() != identity:
                raise ValueError(f"Docker image checksum mismatch: {path}")
            config = json.loads(raw)
            if config["rootfs"]["type"] != "layers":
                raise ValueError(f"Unsupported Docker rootfs: {path}")
            self.configs[identity] = config
            for image_role in sorted(roles):
                parent = ""
                previous = []
                for index, diff in enumerate(config["rootfs"]["diff_ids"]):
                    if not re.fullmatch(r"sha256:[0-9a-f]{64}", diff):
                        raise ValueError(f"Invalid Docker layer reference: {path}")
                    chain = (hashlib.sha256(
                        (parent + " " + diff).encode()
                    ).hexdigest() if parent else diff.removeprefix("sha256:"))
                    database = LAYERS + chain + "/"
                    size = self.references.get(database + "size")
                    if size is not None and (
                        not re.fullmatch(r"[0-9]+", size)
                        or int(size) > 2**63 - 1
                    ):
                        raise ValueError(f"Invalid Docker layer size: {database}")
                    if self.read(database + "diff") != diff:
                        raise ValueError(f"Docker diff reference mismatch: {database}")
                    if self.references.get(database + "parent", "") != parent:
                        raise ValueError(f"Docker parent mismatch: {database}")
                    cache = self.read(database + "cache-id")
                    if not re.fullmatch(r"[0-9a-f]{64}", cache):
                        raise ValueError(f"Invalid Docker cache-id: {database}")
                    if cache in self.caches:
                        existing = next(iter(self.caches[cache]))
                        if self.roles[existing]["chain"] != chain:
                            raise ValueError(f"Reused Docker cache-id: {database}")
                    overlay = "overlay2/" + cache
                    directory = self.entries.get(
                        self.prefix + overlay + "/diff", {},
                    )
                    if directory.get("type") != "5":
                        raise ValueError(f"Missing Docker layer data: {overlay}")
                    link = self.read(overlay + "/link")
                    if not re.fullmatch(r"[A-Za-z0-9_-]+", link):
                        raise ValueError(f"Invalid Docker short link: {overlay}")
                    symlink = self.entries.get(
                        self.prefix + "overlay2/l/" + link, {},
                    )
                    if (symlink.get("type") != "2" or
                            symlink.get("link") != "../" + cache + "/diff"):
                        raise ValueError(f"Dangling Docker short link: {overlay}")
                    expected_lower = ":".join(
                        "l/" + item[1] for item in reversed(previous)
                    )
                    if self.references.get(overlay + "/lower", "") != expected_lower:
                        raise ValueError(f"Docker lower-layer mismatch: {overlay}")
                    role = image_role + "/layers/" + f"{index:04d}"
                    self.alias(self.chains, chain, role)
                    self.alias(self.caches, cache, role)
                    self.alias(self.links, link, role)
                    self.roles[role] = {
                        "image": image_role, "index": index, "chain": chain,
                        "cache": cache,
                        "previous": [item[0] for item in reversed(previous)],
                    }
                    previous.append((role, link))
                    parent = "sha256:" + chain

    def prepare_checksums(self):
        for path, text in self.references.items():
            match = CHECKSUMS.fullmatch(path)
            if not match or match[1] not in self.caches:
                continue
            key = self.prefix + path + "#content"
            if self.entries.get(key) != hashlib.sha256(text.encode()).hexdigest():
                raise ValueError(f"Docker checksum manifest mismatch: {path}")
            images = {self.roles[role]["image"] for role in self.caches[match[1]]}
            caches = {
                info["cache"] for info in self.roles.values()
                if info["image"] in images
            }
            records, removed_docs = {}, False
            for line in text.splitlines():
                record = re.fullmatch(r"([0-9a-f]{32}) [ *](.+)", line)
                if not record or record[2] in records:
                    raise ValueError(f"Invalid dpkg checksum record: {path}")
                checksum, target = record.groups()
                if PurePosixPath(target).is_absolute() or ".." in PurePosixPath(target).parts:
                    raise ValueError(f"Unsafe dpkg checksum target: {path}")
                present = any(
                    self.prefix + "overlay2/" + cache + "/diff/" + target
                    in self.entries for cache in caches
                )
                if not present and re.fullmatch(
                    r"usr/share/(man|doc)/.+\.gz", target,
                ):
                    records[target] = {"removedCompressedDocumentation": True}
                    removed_docs = True
                else:
                    records[target] = checksum
            self.checksum_manifests[path] = records
            if removed_docs:
                self.removed_documentation_checksums.add(path)

    def prepare_status(self):
        for path, text in self.references.items():
            match = STATUS.fullmatch(path)
            if not match or match[1] not in self.caches:
                continue
            key = self.prefix + path + "#content"
            if self.entries.get(key) != hashlib.sha256(text.encode()).hexdigest():
                raise ValueError(f"Docker dpkg status mismatch: {path}")
            # Match the .deb comparator's derived disk-accounting policy only.
            normalized = re.sub(
                r"(?m)^Installed-Size: [0-9]+$",
                "Installed-Size: <derived-package-disk-accounting>", text,
            )
            if normalized != text:
                self.status_manifests[path] = normalized

    def prepare_work_names(self):
        # OverlayFS names temporary work whiteouts after host inode numbers.
        groups = {}
        for key, value in self.entries.items():
            if not key.startswith(self.prefix) or not isinstance(value, dict):
                continue
            path = key[len(self.prefix):]
            match = re.fullmatch(
                r"(overlay2/([0-9a-f]{64})/work/work/)(#[0-9a-f]+)", path,
            )
            if (match and match[2] in self.caches and value.get("type") == "3"
                    and value.get("device") == [0, 0]):
                groups.setdefault(match[1], []).append(path)
        for parent, paths in groups.items():
            for index, path in enumerate(sorted(paths)):
                self.work_names[path] = parent + f"@whiteout-{index:04d}"

    def anchor(self, role):
        return min(self.chains[self.roles[role]["chain"]])

    def copyup_parent(self, cache, target):
        root = self.prefix + "overlay2/" + cache + "/diff/"
        source = root + target
        metadata = self.entries[source]
        if (metadata.get("type") != "0" or metadata.get("pax")
                or reference_member(source[len(self.prefix):])
                or source + "#hardlinks" in self.entries
                or self.entries.get(source + "#format") != "raw"
                or not re.fullmatch(
                    r"[0-9a-f]{64}",
                    str(self.entries.get(source + "#content", "")),
                )):
            return None
        role = min(self.caches[cache])
        parts = target.split("/")
        for parent in [role] + self.roles[role]["previous"]:
            directory = (self.prefix + "overlay2/"
                         + self.roles[parent]["cache"] + "/diff/")
            for index, name in enumerate(parts):
                ancestor = directory + "/".join(parts[:index])
                ancestor = ancestor.rstrip("/")
                info = self.entries.get(ancestor, {})
                if (info and (info.get("type") != "5" or info.get("pax"))
                        or ancestor + "/.wh..wh..opq" in self.entries
                        or ancestor + "/.wh." + name in self.entries):
                    return None
            if parent == role:
                continue
            candidate = directory + target
            if candidate not in self.entries:
                continue
            if (candidate + "#hardlinks" not in self.entries
                    and all(self.entries.get(candidate + suffix)
                            == self.entries.get(source + suffix)
                            for suffix in ("", "#content", "#format"))):
                return candidate
            return None
        return None

    def prepare_copyups(self):
        # dpkg may copy an unchanged lower file up solely because mtimes differ.
        # Only exact, unlinked raw files with unobstructed ancestry are redundant.
        for key, value in self.entries.items():
            if not key.startswith(self.prefix) or not isinstance(value, dict):
                continue
            path = key[len(self.prefix):]
            match = re.fullmatch(r"overlay2/([0-9a-f]{64})/diff/(.+)", path)
            if not match or match[1] not in self.caches:
                continue
            parent = self.copyup_parent(match[1], match[2])
            if parent is not None:
                self.redundant_copyups[path] = parent[len(self.prefix):]

    def paths(self, path):
        path = self.work_names.get(path, path)
        patterns = (
            (r"^overlay2/([0-9a-f]{64})(?=/|#|$)",
             self.caches, "@layers/", "/overlay"),
            (r"^overlay2/l/([^/#]+)(?=/|#|$)",
             self.links, "@layers/", "/link"),
            (r"^image/overlay2/layerdb/sha256/([0-9a-f]{64})(?=/|#|$)",
             self.chains, "@layers/", "/database"),
            (r"^image/overlay2/imagedb/content/sha256/([0-9a-f]{64})(?=/|#|$)",
             self.images, "@images/", "/config"),
            (r"^image/overlay2/imagedb/metadata/sha256/([0-9a-f]{64})(?=/|#|$)",
             self.images, "@images/", "/metadata"),
        )
        for pattern, mapping, start, end in patterns:
            match = re.match(pattern, path)
            if match and match[1] in mapping:
                return [
                    (start + role + end + path[match.end():], role)
                    for role in (sorted(mapping[match[1]]) if mapping is self.images
                                 else [min(mapping[match[1]])])
                ]
        return [(path, None)]

    def metadata(self, value, path, role):
        if not isinstance(value, dict):
            return value
        if path == "volumes/backingFsBlockDev" and value.get("type") == "4":
            # Moby recreates this node for the current host at daemon startup.
            value = dict(value, device="<runtime-backing-filesystem>")
        elif value.get("type") == "1":
            value = dict(value)
            targets = self.paths(str(PurePosixPath(value["link"])))
            image = self.roles.get(role, {}).get("image", role)
            same_image = [
                target for target, target_role in targets
                if self.roles.get(target_role, {}).get("image", target_role) == image
            ]
            value["link"] = same_image[0] if same_image else targets[0][0]
        elif role and re.fullmatch(r"overlay2/l/[^/]+", path):
            value = dict(value)
            value["link"] = "@layers/" + role + "/overlay/diff"
        return value

    def reference(self, path, role):
        if path in self.checksum_manifests:
            return self.checksum_manifests[path]
        if path in self.status_manifests:
            return self.status_manifests[path]
        info = self.roles.get(role)
        if not info:
            return None
        if path.startswith(LAYERS):
            field = path.rsplit("/", 1)[-1]
            if field == "cache-id":
                return "@layers/" + role + "/overlay"
            if field == "diff":
                return "@layers/" + role + "/overlay/diff"
            if field == "parent":
                return ("@layers/" + self.anchor(info["previous"][0]) + "/database"
                        if info["previous"] else "")
            if field == "size":
                # Compressed docs and export representation affect disk accounting.
                return {"derivedStorageAccountingFor": role}
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "overlay2":
            if parts[2] == "link":
                return "@layers/" + role + "/link"
            if parts[2] == "lower":
                return ["@layers/" + self.anchor(parent)
                        for parent in info["previous"]]
        return None

    def canonicalize(self):
        output = {}

        def add(key, value):
            key = self.prefix + key
            if key in output:
                raise ValueError(f"Duplicate canonical Docker member: {key}")
            output[key] = value

        for key, value in self.entries.items():
            if not key.startswith(self.prefix):
                continue
            path = key[len(self.prefix):]
            base, _, field = path.partition("#")
            if (base in self.redundant_copyups
                    and field in ("", "content", "format")):
                continue
            for renamed, role in self.paths(path):
                if field == "content":
                    normalized = self.json.get(base)
                    if base.startswith(CONFIG) and base[len(CONFIG):] in self.configs:
                        normalized = copy.deepcopy(self.configs[base[len(CONFIG):]])
                        normalized["rootfs"]["diff_ids"] = [
                            "@layers/" + self.anchor(
                                role + "/layers/" + f"{index:04d}"
                            )
                            for index, _ in enumerate(
                                normalized["rootfs"]["diff_ids"]
                            )
                        ]
                    if normalized is not None:
                        json_key = renamed.removesuffix("#content") + "#json"
                        for member, content in json_members(normalized, json_key):
                            add(member, content)
                        continue
                    reference = self.reference(base, role)
                    if reference is not None:
                        value = value_digest(reference)
                elif field == "hardlinks" and isinstance(value, list):
                    value = sorted(
                        self.prefix + self.paths(member[len(self.prefix):])[0][0]
                        if member.startswith(self.prefix) else member
                        for member in value
                    )
                add(renamed, self.metadata(value, base, role))
        return output

    def diagnostics(self):
        return {
            "images": {k: sorted(v) for k, v in self.images.items()},
            "chains": {k: sorted(v) for k, v in self.chains.items()},
            "caches": {k: sorted(v) for k, v in self.caches.items()},
            "links": {k: sorted(v) for k, v in self.links.items()},
            "workNames": self.work_names,
            "redundantCopyups": self.redundant_copyups,
            "packageChecksumManifests": sorted(self.checksum_manifests),
            "removedDocumentationChecksumManifests": sorted(
                self.removed_documentation_checksums,
            ),
            "derivedInstalledSizeManifests": sorted(self.status_manifests),
            "backingFilesystemDevice": self.entries.get(
                self.prefix + "volumes/backingFsBlockDev", {},
            ).get("device"),
            "storageSizes": {
                path: value for path, value in self.references.items()
                if path.startswith(LAYERS) and path.endswith("/size")
            },
            "referenceHashes": {
                path: hashlib.sha256(value.encode()).hexdigest()
                for path, value in self.references.items()
            },
        }
