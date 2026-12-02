#!/usr/bin/env python3
"""Rebuild the owning, architecture-independent Perl package with a source backport."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request


ROOT = Path(__file__).resolve().parent
EPOCH = "1795996800"  # 2026-11-30, fixed for reproducible downstream packages.
SUFFIX = "+sonic1"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(*args, **kwargs):
    subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def publish(source, destination):
    destination = Path(destination)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            with source.open("rb") as original:
                shutil.copyfileobj(original, stream)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def rebuild(args):
    info = json.loads((ROOT / "packages.json").read_text())[args.suite]
    if args.versions:
        found = False
        for path in args.versions:
            for line in Path(path).read_text().splitlines():
                if line.startswith(info["package"] + "=="):
                    found = True
                    if line.split("==", 1)[1] != info["version"]:
                        raise ValueError(f"Perl backport input differs from version record: {path}")
        if not found:
            raise ValueError("Perl package is missing from the supplied version records")
    with tempfile.TemporaryDirectory(prefix="sonic-perl-") as directory:
        work = Path(directory)
        original = Path(args.input).resolve() if args.input else work / "original.deb"
        if not args.input:
            with urllib.request.urlopen(info["url"], timeout=60) as response:
                with original.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
        if sha256(original) != info["sha256"]:
            raise ValueError("Perl package SHA256 differs from packages.json")
        for path in args.base_control:
            with tarfile.open(path) as archive:
                controls = [entry for entry in archive
                            if entry.name.removeprefix("./") == "control" and entry.isfile()]
                if len(controls) != 1:
                    raise ValueError(f"Ambiguous base package control: {path}")
                fields = archive.extractfile(controls[0]).read().decode()
            package_match = re.search(r"^Package: (.+)$", fields, re.MULTILINE)
            version_match = re.search(r"^Version: (.+)$", fields, re.MULTILINE)
            if not package_match or package_match[1] != info["package"] or not version_match:
                raise ValueError(f"Unexpected base package control: {path}")
            comparison = subprocess.run(
                [args.dpkg, "--compare-versions", version_match[1], "le", info["version"]],
                check=False,
            )
            if comparison.returncode == 1:
                raise ValueError(f"Perl backport would downgrade base package: {path}")
            comparison.check_returncode()

        root = work / "root"
        run(args.dpkg_deb, "--raw-extract", original, root)
        control_path = root / "DEBIAN/control"
        control = control_path.read_text()
        for field, expected in (
            ("Package", info["package"]),
            ("Version", info["version"]),
            ("Architecture", "all"),
        ):
            match = re.search(rf"^{field}: (.+)$", control, re.MULTILINE)
            if not match or match[1] != expected:
                raise ValueError(f"Unexpected Perl package {field}")

        library = root / "usr/share/perl" / info["perl_version"]
        module = library / "Archive/Tar.pm"
        old_size = module.stat().st_size
        patch = work / "archive-tar-size-limit.patch"
        patch.write_bytes((ROOT / patch.name).read_bytes().replace(b"\r\n", b"\n"))
        run(args.patch_tool, "--batch", "--forward", "--fuzz=0", "-p1",
            "-d", library, "-i", patch)
        module.with_suffix(".pm.orig").unlink(missing_ok=True)

        # Test only Archive::Tar from the target package; the builder keeps its
        # own matching core/XS modules, including when building Bookworm on Trixie.
        test_library = work / "test-library"
        shutil.copytree(library / "Archive", test_library / "Archive")
        run(args.perl, "-I", test_library, ROOT / "t/size-limit.t")

        receipt = root / "usr/share/sonic/security-backports" / (info["package"] + ".json")
        for parent in (root / "usr/share/sonic", receipt.parent):
            parent.mkdir(exist_ok=True)
            parent.chmod(0o755)
        receipt.write_text(json.dumps({
            "cve": "CVE-2026-9538",
            "base_package": info,
            "patch_sha256": sha256(patch),
            "module_sha256": sha256(module),
            "upstream_commit": "f9af01426038e29d9578825a0cd3626946ab08c7",
            "behavior": "1 GiB padded entry limit; terminal read failure on rejection",
        }, indent=2, sort_keys=True) + "\n")
        receipt.chmod(0o644)
        version = info["version"] + SUFFIX
        control = re.sub(r"^Version: .+$", "Version: " + version,
                         control, flags=re.MULTILINE)
        size_delta = ((max(0, module.stat().st_size - old_size) + 1023) // 1024
                      + (receipt.stat().st_size + 1023) // 1024)
        control = re.sub(
            r"^Installed-Size: (\d+)$",
            lambda match: "Installed-Size: " + str(int(match[1]) + size_delta),
            control, flags=re.MULTILINE,
        )
        control = control.rstrip() + "\nX-Sonic-Security-Backport: CVE-2026-9538\n"
        control_path.write_text(control)
        with (root / "DEBIAN/md5sums").open("w") as checksums:
            for path in sorted(root.rglob("*")):
                relative = path.relative_to(root)
                if path.is_file() and not path.is_symlink() and relative.parts[0] != "DEBIAN":
                    with path.open("rb") as stream:
                        digest = hashlib.file_digest(
                            stream, lambda: hashlib.md5(usedforsecurity=False)
                        ).hexdigest()
                    checksums.write(f"{digest}  {relative.as_posix()}\n")
        for path in (module, receipt, control_path, root / "DEBIAN/md5sums"):
            os.utime(path, (int(EPOCH), int(EPOCH)))
        environment = dict(os.environ, SOURCE_DATE_EPOCH=EPOCH)
        package = work / "patched.deb"
        run(args.dpkg_deb, "--build", "--root-owner-group", "--threads-max=2", "-Zxz", "-z6",
            root, package, env=environment)
        if args.runtime:
            runtime = work / "runtime.tar"
            with runtime.open("wb") as stream:
                run(args.dpkg_deb, "--fsys-tarfile", package, stdout=stream)
            publish(runtime, args.runtime)
        if args.control:
            publish(control_path, args.control)
        if args.control_tar:
            control_tar = work / "control.tar"
            with control_tar.open("wb") as stream:
                run(args.dpkg_deb, "--ctrl-tarfile", package, stdout=stream)
            publish(control_tar, args.control_tar)
        publish(package, args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", required=True, choices=["bookworm", "trixie"])
    parser.add_argument("--input", help="Already downloaded package, checked against the pinned SHA256")
    parser.add_argument("--output", required=True)
    parser.add_argument("--runtime", help="Also export the exact rebuilt package's filesystem TAR")
    parser.add_argument("--control", help="Also export its finalized Debian control")
    parser.add_argument("--control-tar", help="Also export its complete Debian control TAR")
    parser.add_argument("--base-control", action="append", default=[],
                        help="Refuse to replace a newer image APT package with this backport")
    parser.add_argument("--versions", action="append", default=[],
                        help="Check distribution version records before a Make package build")
    parser.add_argument("--dpkg-deb", default="dpkg-deb")
    parser.add_argument("--dpkg", default="dpkg")
    parser.add_argument("--patch-tool", default="patch")
    parser.add_argument("--perl", default="perl")
    rebuild(parser.parse_args())


if __name__ == "__main__":
    main()
