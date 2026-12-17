#!/usr/bin/env python3
"""Regression cases for Docker storage IDs inside installer payloads."""

import copy
import gzip
import hashlib
import io
import json
import tarfile
import tempfile
import unittest

from cache_docker_manifest import (
    CONFIG, LAYERS, REPOSITORIES, DockerStore, reference_member,
)
from cache_installer_manifest import (
    Inventory, MemberInspectionError, canonicalize_hardlinks,
)


PREFIX = "installer/fs.zip!/dockerfs.tar.gz!/"


def fixture(seed, changing="same", tool="correct", created="same", env="correct",
            layers=None):
    entries, references = {}, {}

    def put(path, data=b"", kind="0", link=""):
        entries[PREFIX + path] = {"type": kind, "mode": 0o755, "link": link}
        if kind == "0":
            entries[PREFIX + path + "#format"] = "raw"
            entries[PREFIX + path + "#content"] = hashlib.sha256(data).hexdigest()
            if reference_member(path):
                references[path] = data.decode()

    diffs, previous = [], []
    parent = ""
    for index, (path, data) in enumerate(layers if layers is not None else (
        ("changing", changing), ("usr/bin/tool", tool),
    )):
        diff = "sha256:" + hashlib.sha256(f"{seed}-diff-{index}".encode()).hexdigest()
        chain = (hashlib.sha256((parent + " " + diff).encode()).hexdigest()
                 if parent else diff.removeprefix("sha256:"))
        cache = hashlib.sha256(f"{seed}-cache-{index}".encode()).hexdigest()
        short = seed.upper() * 25 + str(index)
        database = LAYERS + chain + "/"
        put(database + "diff", diff.encode())
        put(database + "cache-id", cache.encode())
        put(database + "size", str(100 + ord(seed)).encode())
        if parent:
            put(database + "parent", parent.encode())
        overlay = "overlay2/" + cache
        put(overlay, kind="5")
        put(overlay + "/diff", kind="5")
        put(overlay + "/diff/" + path, data.encode())
        put(overlay + "/link", short.encode())
        work = overlay + "/work/work/#" + f"{ord(seed) + index:x}"
        put(work, kind="3")
        entries[PREFIX + work].update(device=[0, 0], mode=0)
        put("overlay2/l/" + short, kind="2", link="../" + cache + "/diff")
        if previous:
            put(overlay + "/lower", ":".join(
                "l/" + link for link in reversed(previous)
            ).encode())
        previous.append(short)
        parent = "sha256:" + chain
        diffs.append(diff)
    config = json.dumps({
        "rootfs": {"type": "layers", "diff_ids": diffs},
        "created": created, "config": {"Env": ["APP=" + env]},
    }).encode()
    identity = hashlib.sha256(config).hexdigest()
    put(CONFIG + identity, config)
    put(REPOSITORIES, json.dumps({"Repositories": {
        "docker-fixture": {"docker-fixture:latest": "sha256:" + identity},
        "docker-alias": {"docker-alias:latest": "sha256:" + identity},
    }}).encode())
    put("volumes/backingFsBlockDev", kind="4")
    entries[PREFIX + "volumes/backingFsBlockDev"].update(
        device=[8, ord(seed)], mode=0o600,
    )
    return entries, references


def canonical(entries, references):
    return DockerStore(entries, references, PREFIX).canonicalize()


def package_metadata_fixture(name, text):
    entries, references = fixture("a")
    root = next(k for k in entries if k.endswith("/diff/changing"))
    path = root[len(PREFIX):].removesuffix("changing") + "var/lib/dpkg/" + name
    entries[PREFIX + path] = {"type": "0", "mode": 0o644, "link": ""}
    entries[PREFIX + path + "#format"] = "raw"
    entries[PREFIX + path + "#content"] = hashlib.sha256(text.encode()).hexdigest()
    references[path] = text
    return entries, references


def differences(left, right):
    return {key for key in left.keys() | right.keys()
            if left.get(key) != right.get(key)}


class DockerManifestTests(unittest.TestCase):
    def test_exact_unlinked_raw_copyups_are_storage_representation_only(self):
        entries, references = fixture("a", layers=(
            ("usr/bin/tool", "same"), ("usr/bin/tool", "same"),
        ))
        lower, upper = [k for k in entries if k.endswith("/diff/usr/bin/tool")]
        without_copy = {k: v for k, v in entries.items()
                        if k not in {upper, upper + "#content", upper + "#format"}}
        store = DockerStore(entries, references, PREFIX)
        self.assertEqual(store.canonicalize(),
                         canonical(without_copy, references))
        self.assertEqual(store.redundant_copyups, {
            upper[len(PREFIX):]: lower[len(PREFIX):],
        })

    def test_copyup_payload_metadata_and_hardlink_changes_are_retained(self):
        for variant in ("content", "mode", "uid", "gid", "hardlinks",
                        "upper-hardlinks", "format", "type", "pax"):
            with self.subTest(variant=variant):
                entries, references = fixture("a", layers=(
                    ("usr/bin/tool", "same"), ("usr/bin/tool", "same"),
                ))
                lower, upper = [k for k in entries
                                if k.endswith("/diff/usr/bin/tool")]
                if variant == "content":
                    entries[upper + "#content"] = hashlib.sha256(
                        b"stale",
                    ).hexdigest()
                elif variant in ("hardlinks", "upper-hardlinks"):
                    member = lower if variant == "hardlinks" else upper
                    entries[member + "#hardlinks"] = [member, member + "-alias"]
                elif variant == "format":
                    entries[upper + "#format"] = "gzip"
                elif variant == "type":
                    entries[upper].update(type="2", link="/elsewhere")
                elif variant == "pax":
                    entries[upper]["pax"] = {"SCHILY.xattr.user.test": "value"}
                else:
                    entries[upper][variant] = 1
                store = DockerStore(entries, references, PREFIX)
                self.assertFalse(store.redundant_copyups)
                self.assertTrue(any(k.endswith("/overlay/diff/usr/bin/tool")
                                    and "/layers/0001/" in k
                                    for k in store.canonicalize()))

    def test_copyup_lookup_respects_opaque_whiteout_and_symlink_ancestors(self):
        for variant in ("whiteout", "opaque-marker", "opaque-xattr", "symlink"):
            with self.subTest(variant=variant):
                entries, references = fixture("a", layers=(
                    ("usr/bin/tool", "same"), ("usr/bin/tool", "same"),
                ))
                upper = [k for k in entries
                         if k.endswith("/diff/usr/bin/tool")][-1]
                directory = upper.removesuffix("/tool")
                if variant == "whiteout":
                    entries[directory + "/.wh.tool"] = {
                        "type": "3", "device": [0, 0],
                    }
                elif variant == "opaque-marker":
                    entries[directory + "/.wh..wh..opq"] = {"type": "0"}
                elif variant == "opaque-xattr":
                    entries[directory] = {
                        "type": "5",
                        "pax": {"SCHILY.xattr.trusted.overlay.opaque": "y"},
                    }
                else:
                    entries[directory] = {"type": "2", "link": "/elsewhere"}
                self.assertFalse(DockerStore(
                    entries, references, PREFIX,
                ).redundant_copyups)

    def test_copyup_lookup_does_not_skip_an_intervening_changed_file(self):
        entries, references = fixture("a", layers=(
            ("usr/bin/tool", "base"), ("usr/bin/tool", "changed"),
            ("usr/bin/tool", "base"),
        ))
        self.assertFalse(DockerStore(entries, references, PREFIX).redundant_copyups)

    def test_corrupt_tar_gzip_checksum_is_not_accepted(self):
        payload = io.BytesIO()
        with tarfile.open(fileobj=payload, mode="w"):
            pass
        compressed = bytearray(gzip.compress(payload.getvalue()))
        compressed[-8] ^= 1
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(MemberInspectionError, "dockerfs.tar.gz"):
                Inventory(work).stream(io.BytesIO(compressed),
                                       "dockerfs.tar.gz", "dockerfs.tar.gz")

    def test_real_tar_reader_retains_diagnostics_and_detects_layer_drift(self):
        def inspect(seed, tool="correct", large_metadata=False):
            entries, references = fixture(seed)
            if large_metadata:
                root = next(k for k in entries if k.endswith("/diff/changing"))
                path = root[len(PREFIX):].removesuffix("changing")
                path += "var/lib/dpkg/info/large.md5sums"
                references[path] = "".join(
                    "0" * 32 + f"  usr/include/boost/header_{index}.hpp\n"
                    for index in range(20000)
                )
                self.assertGreater(len(references[path]), 1024 * 1024)
                entries[PREFIX + path] = {
                    "type": "0", "mode": 0o644, "link": "",
                }
                status = path.removesuffix("info/large.md5sums") + "status"
                references[status] = "".join(
                    f"Package: fixture-{index}\nStatus: install ok installed\n"
                    "Installed-Size: 123\nVersion: 1.0\n\n"
                    for index in range(20000)
                )
                self.assertGreater(len(references[status]), 1024 * 1024)
                entries[PREFIX + status] = {
                    "type": "0", "mode": 0o644, "link": "",
                }
            payload = io.BytesIO()
            with tarfile.open(fileobj=payload, mode="w") as archive:
                for key, metadata in entries.items():
                    if not isinstance(metadata, dict):
                        continue
                    path = key[len(PREFIX):]
                    item = tarfile.TarInfo(path)
                    item.type = metadata["type"].encode()
                    item.mode = metadata["mode"]
                    item.linkname = metadata["link"]
                    if item.isfile():
                        fallback = tool if path.endswith("/usr/bin/tool") else "same"
                        data = references.get(path, fallback).encode()
                        item.size = len(data)
                        archive.addfile(item, io.BytesIO(data))
                    else:
                        archive.addfile(item)
            with tempfile.TemporaryDirectory() as work:
                inventory = Inventory(work)
                inventory.stream(io.BytesIO(gzip.compress(payload.getvalue())),
                                 "dockerfs.tar.gz", "dockerfs.tar.gz")
                return inventory

        left, right, stale = inspect("a"), inspect("b"), inspect("c", tool="stale")
        self.assertEqual(left.entries, right.entries)
        self.assertNotEqual(left.diagnostics, right.diagnostics)
        self.assertTrue(any("usr/bin/tool#content" in key
                            for key in differences(left.entries, stale.entries)))
        large = inspect("d", large_metadata=True)
        self.assertTrue(any("large.md5sums" in key for key in large.entries))
        self.assertTrue(any("/var/lib/dpkg/status" in key for key in large.entries))

    def test_runtime_and_content_ids_do_not_change_logical_members(self):
        left = canonical(*fixture("a"))
        right = canonical(*fixture("b"))
        self.assertEqual(left, right)

    def test_new_binary_and_config_drift_are_not_masked_by_fresh_noise(self):
        left = canonical(*fixture("a", changing="A", created="A"))
        right = canonical(*fixture("b", changing="B", created="B"))
        known = canonical(*fixture("c", changing="C", created="C"))
        stale = canonical(*fixture("d", changing="D", created="D",
                                   tool="stale", env="stale"))
        baseline = differences(left, right)
        self.assertTrue(baseline)
        self.assertTrue(differences(left, known) <= baseline)
        new = differences(left, stale) - baseline
        self.assertTrue(any("usr/bin/tool#content" in key for key in new))
        self.assertTrue(any("#json/config/Env/0" in key for key in new))

    def test_broken_graph_references_fail_closed(self):
        entries, references = fixture("a")
        cache_path = next(k for k in references if k.endswith("/cache-id"))
        lower_path = next(k for k in references if k.endswith("/lower"))
        config_path = next(k for k in references if k.startswith(CONFIG))
        size_path = next(k for k in references if k.endswith("/size"))
        for path, replacement in (
            (cache_path, "0" * 64),
            (lower_path, "l/missing"),
            (config_path, "{}"),
            (size_path, "invalid"),
        ):
            with self.subTest(path=path):
                changed = dict(references, **{path: replacement})
                with self.assertRaises(ValueError):
                    canonical(entries, changed)

    def test_permissions_are_preserved_and_scalar_values_are_hashed(self):
        entries, references = fixture("a", env="do-not-publish-this-value")
        left = canonical(entries, references)
        changed = copy.deepcopy(entries)
        path = next(k for k in entries if k.endswith("/diff/usr/bin/tool"))
        changed[path]["mode"] = 0o700
        self.assertTrue(differences(left, canonical(changed, references)))
        self.assertNotIn("do-not-publish-this-value", json.dumps(left))

    def test_nested_executable_named_link_is_not_reference_metadata(self):
        self.assertTrue(reference_member("overlay2/id/link"))
        self.assertFalse(reference_member("overlay2/id/diff/usr/bin/link"))

    def test_only_docker_host_device_identity_is_cosmetic(self):
        entries, references = fixture("a")
        left = canonical(entries, references)
        changed = copy.deepcopy(entries)
        changed[PREFIX + "volumes/backingFsBlockDev"]["mode"] = 0o666
        self.assertTrue(differences(left, canonical(changed, references)))
        path = next(k for k in entries if k.endswith("/diff/usr/bin/tool"))
        device = path.removesuffix("usr/bin/tool") + "dev/example"
        entries[device] = {"type": "4", "mode": 0o600, "device": [8, 1]}
        changed = copy.deepcopy(entries)
        changed[device]["device"] = [8, 2]
        self.assertTrue(differences(canonical(entries, references),
                                    canonical(changed, references)))

    def test_removed_compressed_doc_checksums_do_not_hide_present_metadata(self):
        def checksum_fixture(seed, checksum, present=False, documentation=True):
            entries, references = fixture(seed)
            member = next(k for k in entries if k.endswith("/diff/changing"))
            root = member[len(PREFIX):].removesuffix("changing")
            target = ("usr/share/man/man1/fixture.1.gz" if documentation
                      else "usr/bin/absent")
            path = root + "var/lib/dpkg/info/fixture.md5sums"
            text = checksum * 32 + "  " + target + "\n"
            entries[PREFIX + path] = {"type": "0", "mode": 0o644, "link": ""}
            entries[PREFIX + path + "#format"] = "raw"
            entries[PREFIX + path + "#content"] = hashlib.sha256(text.encode()).hexdigest()
            references[path] = text
            if present:
                member = next(k for k in entries if k.endswith("/diff/usr/bin/tool"))
                data_root = member.removesuffix("usr/bin/tool")
                entries[data_root + target] = {
                    "type": "0", "mode": 0o644, "link": "",
                }
                entries[data_root + target + "#content"] = "same payload"
            return canonical(entries, references)

        self.assertEqual(checksum_fixture("a", "a"),
                         checksum_fixture("b", "b"))
        self.assertNotEqual(checksum_fixture("a", "a", present=True),
                            checksum_fixture("b", "b", present=True))
        self.assertNotEqual(checksum_fixture("a", "a", documentation=False),
                            checksum_fixture("b", "b", documentation=False))

    def test_checksum_record_order_does_not_hide_checksum_changes(self):
        first = "a" * 32 + "  usr/lib/first.so\n"
        second = "b" * 32 + "  usr/lib/second.so\n"

        def inspect(text):
            return canonical(*package_metadata_fixture("info/libsai.md5sums", text))

        left = inspect(first + second)
        self.assertEqual(left, inspect(second + first))
        self.assertNotEqual(left, inspect(first + second.replace("b", "c", 1)))
        self.assertNotEqual(left, inspect(first + second.replace("second", "other")))
        self.assertNotEqual(left, inspect(first))
        with self.assertRaisesRegex(ValueError, "Invalid dpkg checksum record"):
            inspect(first + first)

    def test_dpkg_status_only_normalizes_derived_installed_size(self):
        text = (
            "Package: fixture\nStatus: install ok installed\nInstalled-Size: 123\n"
            "Version: 1.0\nDepends: dependency\nX-Fixture: original\n"
            "Description: fixture\n Installed-Size: 123\n\n"
        )
        for name in ("status", "status-old"):
            with self.subTest(name=name):
                def inspect(value):
                    return canonical(*package_metadata_fixture(name, value))

                left = inspect(text)
                self.assertEqual(left, inspect(text.replace(
                    "\nInstalled-Size: 123\n", "\nInstalled-Size: 456\n",
                )))
                for old, new in (
                    ("Version: 1.0", "Version: 2.0"),
                    ("install ok installed", "deinstall ok config-files"),
                    ("Depends: dependency", "Depends: different"),
                    ("X-Fixture: original", "X-Fixture: different"),
                    (" Installed-Size: 123", " Installed-Size: 456"),
                    ("\nInstalled-Size: 123\n", "\nInstalled-Size: -1\n"),
                    ("\nInstalled-Size: 123\n", "\n"),
                ):
                    with self.subTest(change=new):
                        self.assertNotEqual(left, inspect(text.replace(old, new)))

    def test_dpkg_status_reference_must_match_captured_content(self):
        entries, references = package_metadata_fixture(
            "status", "Package: fixture\nInstalled-Size: 123\n",
        )
        path = next(k for k in references if k.endswith("/var/lib/dpkg/status"))
        references[path] = references[path].replace("123", "456")
        with self.assertRaisesRegex(ValueError, "Docker dpkg status mismatch"):
            canonical(entries, references)

    def test_tar_hardlink_payload_member_choice_is_cosmetic(self):
        def archive(reverse=False, content="same"):
            first, second = ("b", "a") if reverse else ("a", "b")
            entries = {
                "tar!/" + first: {"type": "0", "link": "", "mode": 0o755},
                "tar!/" + first + "#format": "raw",
                "tar!/" + first + "#content": content,
                "tar!/" + second: {
                    "type": "1", "link": first, "mode": 0o755,
                },
            }
            canonicalize_hardlinks(entries, "tar!/")
            return entries

        self.assertEqual(archive(), archive(reverse=True))
        self.assertNotEqual(archive(), archive(reverse=True, content="stale"))
        broken = {"tar!/a": {"type": "1", "link": "missing", "mode": 0o755}}
        with self.assertRaisesRegex(ValueError, "Missing tar hardlink"):
            canonicalize_hardlinks(broken, "tar!/")
        symlinks = {
            "tar!/a": {"type": "2", "link": "destination", "mode": 0o777},
            "tar!/b.gz": {"type": "1", "link": "a", "mode": 0o777},
        }
        canonicalize_hardlinks(symlinks, "tar!/")
        self.assertEqual(symlinks["tar!/a"], symlinks["tar!/b.gz"])


if __name__ == "__main__":
    unittest.main()
