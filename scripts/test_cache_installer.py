#!/usr/bin/env python3
"""Small real installer fixtures for the cache-equivalence comparator."""

import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile


SCRIPTS = Path(__file__).resolve().parent
TOOLS = ("mksquashfs", "unsquashfs", "qemu-img", "sfdisk",
         "debugfs", "mkfs.ext4", "fakeroot")


@unittest.skipUnless(all(shutil.which(tool) for tool in TOOLS),
                     "real squashfs/disk fixture tools required")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def command(self, *args, **kwargs):
        return subprocess.run(
            args, check=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, **kwargs,
        )

    def squashfs(self, name, changing="A", tool="correct", mode=0o775,
                 capability=None, unreadable=False, extra_files=None):
        root = self.root / (name + "-root")
        (root / "usr/local/bin").mkdir(parents=True)
        (root / "usr/local/bin/tool").write_text(tool)
        (root / "usr/local/bin/current").symlink_to("tool")
        os.link(root / "usr/local/bin/tool", root / "usr/local/bin/hardlink")
        (root / "usr/local/bin").chmod(mode)
        (root / "changing").write_text(changing)
        for path, content in (extra_files or {}).items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        image = self.root / (name + ".squashfs")
        args = [
            "mksquashfs", str(root), str(image), "-noappend", "-no-progress",
            "-processors", "2", "-all-root", "-mkfs-time", "1", "-all-time", "1",
        ]
        if unreadable:
            args.extend(("-p", "usr/local/bin/tool m 0000 0 0"))
        if capability:
            self.command(
                "fakeroot", "python3", "-c",
                "import os,subprocess,sys; "
                "os.setxattr(sys.argv[1], 'security.capability', "
                "bytes.fromhex(sys.argv[2])); "
                "subprocess.run(sys.argv[3:], check=True)",
                str(root / "usr/local/bin/tool"), capability, *args,
            )
        else:
            self.command(*args)
        return image

    def onie(self, name, squashfs, stamp=1, header_comment="fixture"):
        filesystem = io.BytesIO()
        with zipfile.ZipFile(filesystem, "w", zipfile.ZIP_DEFLATED) as archive:
            info = zipfile.ZipInfo("fs.squashfs", (2020 + stamp, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            archive.writestr(info, squashfs.read_bytes())
        payload = io.BytesIO()
        with tarfile.open(fileobj=payload, mode="w") as archive:
            info = tarfile.TarInfo("installer/fs.zip")
            data = filesystem.getvalue()
            info.size = len(data)
            info.mode = 0o644
            info.mtime = stamp
            archive.addfile(info, io.BytesIO(data))
        data = payload.getvalue()
        # Match ONIE's required non-security checksum in the fixture.
        # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
        checksum = hashlib.sha1(data, usedforsecurity=False).hexdigest()
        header = (
            f"#!/bin/sh\n# {header_comment}\n"
            f"payload_image_size={len(data)}\n"
            f"payload_sha1={checksum}\n"
            "exit_marker\n"
        ).encode()
        image = self.root / (name + ".bin")
        image.write_bytes(header + data)
        return image

    def disk(self, name, squashfs, label, cluster_size):
        filesystem = self.root / (name + "-ext4-root")
        (filesystem / "image-HEAD.fixture").mkdir(parents=True)
        shutil.copyfile(squashfs, filesystem / "image-HEAD.fixture/fs.squashfs")
        partition = self.root / (name + ".ext4")
        with partition.open("wb") as target:
            target.truncate(32 * 1024 * 1024)
        self.command(
            "mkfs.ext4", "-F", "-q", "-d", str(filesystem), str(partition),
        )
        raw = self.root / (name + ".raw")
        with raw.open("wb") as target:
            target.truncate(64 * 1024 * 1024)
        # A boot flag changes the columns of fdisk's DOS table.
        boot = ", bootable" if label == "dos" else ""
        self.command(
            "sfdisk", "--no-reread", str(raw),
            input=(f"label: {label}\nstart=2048, size=8192{boot}\n"
                   "start=10240, size=65536\n").encode(),
        )
        with raw.open("r+b") as target, partition.open("rb") as source:
            target.seek(10240 * 512)
            shutil.copyfileobj(source, target)
        qcow = self.root / (name + ".qcow2")
        self.command(
            "qemu-img", "convert", "-f", "raw", "-O", "qcow2",
            "-o", f"cluster_size={cluster_size}", str(raw), str(qcow),
        )
        image = self.root / (name + ".img.gz")
        image.write_bytes(gzip.compress(qcow.read_bytes(), mtime=cluster_size))
        return image

    def compare(self, name, left, right, baseline=None, generate=False, env=None):
        fixture = self.root / name
        for side, source in (("A", left), ("B", right)):
            destination = fixture / side / "target"
            destination.mkdir(parents=True)
            suffix = ".bin" if str(source).endswith(".bin") else ".img.gz"
            shutil.copyfile(source, destination / ("sonic-vs" + suffix))
        report = fixture / "report"
        args = [
            "bash", str(SCRIPTS / "verify_cache_equivalence.sh"),
            "--dir-a", str(fixture / "A"), "--dir-b", str(fixture / "B"),
            "--level", "5", "--output-dir", str(report), "--json",
            "--no-diffoscope",
        ]
        if baseline:
            args.extend(("--baseline", str(baseline)))
        if generate:
            args.append("--generate-baseline")
        result = subprocess.run(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=env,
        )
        output = report / "equivalence-report.json"
        self.assertTrue(output.exists(), result.stdout + result.stderr)
        data = json.loads(output.read_text())
        self.assertEqual(len(data["results"]), 1, result.stdout + result.stderr)
        return result, data["results"][0], output

    def test_onie_nested_payload_timestamps_are_cosmetic(self):
        squashfs = self.squashfs("root")
        left = self.onie("a", squashfs, stamp=1)
        right = self.onie("b", squashfs, stamp=2)
        result, entry, _ = self.compare("timestamps", left, right)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "COSMETIC")

    def test_archive_suffixes_without_archive_magic_are_compared_raw(self):
        contents = {
            "usr/share/doc/README.gz": b"automatically generated plain text",
            "usr/share/examples/sample.tar": b"not a tar archive",
            "usr/share/examples/sample.zip": b"not a zip archive",
            "usr/share/examples/sample.squashfs": b"not a squashfs image",
        }
        left = self.onie("a", self.squashfs("a", extra_files=contents), stamp=1)
        right = self.onie("b", self.squashfs("b", extra_files=contents), stamp=2)
        result, entry, _ = self.compare("opaque-equal", left, right)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "COSMETIC")
        contents["usr/share/doc/README.gz"] = b"stale plain text"
        changed = self.onie("c", self.squashfs("c", extra_files=contents))
        result, entry, _ = self.compare("opaque-drift", left, changed)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "SEMANTIC")

    def test_gzip_format_change_is_not_hidden_by_equal_decoded_bytes(self):
        path = "usr/share/doc/README.gz"
        left = self.onie("a", self.squashfs("a", extra_files={path: b"content"}))
        right = self.onie("b", self.squashfs(
            "b", extra_files={path: gzip.compress(b"content")},
        ))
        result, entry, _ = self.compare("gzip-type", left, right)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "SEMANTIC")

    def test_corrupt_recognized_gzip_fails_with_exact_member_context(self):
        path = "usr/share/doc/README.gz"
        left = self.onie("a", self.squashfs(
            "a", extra_files={path: gzip.compress(b"content")},
        ))
        right = self.onie("b", self.squashfs(
            "b", extra_files={path: gzip.compress(b"content")[:-3]},
        ))
        result, entry, report = self.compare("gzip-corrupt", left, right)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "ERROR")
        log = (report.parent / "installer-details/sonic-vs.bin/extraction.log")
        self.assertIn("installer/fs.zip!/fs.squashfs!/" + path, log.read_text())

    def test_dos_and_gpt_qcow_layout_changes_are_cosmetic(self):
        squashfs = self.squashfs("root")
        left = self.disk("dos", squashfs, "dos", 65536)
        right = self.disk("gpt", squashfs, "gpt", 131072)
        result, entry, _ = self.compare("disks", left, right)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "COSMETIC")

    def test_qcow_payload_drift_outside_selected_config_paths_is_semantic(self):
        left = self.disk("a", self.squashfs("a"), "dos", 65536)
        right = self.disk(
            "b", self.squashfs("b", tool="stale"), "gpt", 131072,
        )
        result, entry, _ = self.compare("disk-drift", left, right)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "SEMANTIC")

    def test_embedded_squashfs_uses_seekable_input_and_skips_false_magic(self):
        squashfs = self.squashfs("root").read_bytes()
        left = self.root / "a.img.gz"
        right = self.root / "b.img.gz"
        left.write_bytes(gzip.compress(b"hsqs" + b"\0" * 4092 + squashfs))
        right.write_bytes(gzip.compress(b"padding" + b"\0" * 4089 + squashfs))
        result, entry, _ = self.compare("offset", left, right)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "COSMETIC")

    def test_truncated_partition_cannot_fall_back_to_magic_scan(self):
        left = self.disk("a", self.squashfs("root"), "dos", 65536)
        raw = self.root / "a.raw"
        with raw.open("r+b") as target:
            target.truncate(16 * 1024 * 1024)
        right = self.root / "truncated.img.gz"
        right.write_bytes(gzip.compress(raw.read_bytes()))
        result, entry, _ = self.compare("bad-partition", left, right)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "ERROR")

    def test_new_binary_drift_is_not_masked_by_fresh_baseline(self):
        images = {
            side: self.onie(side, self.squashfs(side, changing=side, tool=tool))
            for side, tool in (("a", "correct"), ("b", "correct"),
                               ("c", "stale"), ("d", "correct"))
        }
        result, _, baseline = self.compare(
            "baseline", images["a"], images["b"], generate=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result, entry, _ = self.compare(
            "known", images["a"], images["d"], baseline=baseline,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "BASELINE_NONDETERMINISM")
        result, entry, report = self.compare(
            "drift", images["a"], images["c"], baseline=baseline,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "SEMANTIC")
        differences = json.loads((
            report.parent / "installer-details/sonic-vs.bin/differences.json"
        ).read_text())
        self.assertTrue(any("usr/local/bin/tool#content" in key
                            for key in differences))

    def test_directory_permissions_are_not_cosmetic(self):
        left = self.onie("a", self.squashfs("a", mode=0o775))
        right = self.onie("b", self.squashfs("b", mode=0o755))
        result, entry, _ = self.compare("modes", left, right)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "SEMANTIC")

    def test_security_capabilities_survive_unprivileged_inspection(self):
        left = self.onie("a", self.squashfs(
            "a", capability="0000000200200000000000000000000000000000",
        ))
        right = self.onie("b", self.squashfs(
            "b", capability="0000000200100000000000000000000000000000",
        ))
        result, entry, report = self.compare("capabilities", left, right)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "SEMANTIC")
        details = report.parent / "installer-details/sonic-vs.bin"
        manifest = json.loads((details / "manifest-A.json").read_text())
        self.assertEqual(
            manifest["installer/fs.zip!/fs.squashfs!/usr/local/bin/tool#xattrs"],
            {"security.capability": "0000000200200000000000000000000000000000"},
        )

    def test_zero_mode_payload_files_remain_inspectable(self):
        squashfs = self.squashfs("root", unreadable=True)
        left = self.onie("a", squashfs, stamp=1)
        right = self.onie("b", squashfs, stamp=2)
        result, entry, _ = self.compare("unreadable", left, right)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "COSMETIC")

    def test_partial_extraction_is_an_error_even_with_many_files(self):
        squashfs = self.squashfs("root")
        left = self.onie("a", squashfs, stamp=1)
        right = self.onie("b", squashfs, stamp=2)
        commands = self.root / "commands"
        commands.mkdir()
        extractor = commands / "unsquashfs"
        extractor.write_text(
            "#!/usr/bin/python3\n"
            "from pathlib import Path\n"
            "import subprocess,sys\n"
            "if '-lln' in sys.argv:\n"
            f"    sys.exit(subprocess.run([{shutil.which('unsquashfs')!r}, "
            "*sys.argv[1:]]).returncode)\n"
            "root = Path(sys.argv[sys.argv.index('-d') + 1])\n"
            "root.mkdir()\n"
            "for index in range(101):\n"
            "    (root / str(index)).write_text('partial')\n"
            "sys.exit(2)\n"
        )
        extractor.chmod(0o755)
        environment = dict(os.environ, PATH=f"{commands}:{os.environ['PATH']}")
        result, entry, _ = self.compare(
            "partial", left, right, env=environment,
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "ERROR")

    def test_changed_header_and_truncated_payload_fail_closed(self):
        squashfs = self.squashfs("root")
        left = self.onie("a", squashfs)
        right = self.onie("b", squashfs, header_comment="changed installer code")
        result, entry, _ = self.compare("header", left, right)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "SEMANTIC")
        right.write_bytes(right.read_bytes()[:-512])
        result, entry, _ = self.compare("truncated", left, right)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(entry["classification"], "ERROR")


if __name__ == "__main__":
    unittest.main()
