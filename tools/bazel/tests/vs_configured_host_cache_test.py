"""Exercise the configured-host Bazel action with fresh output bases and a private disk cache."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/bazel/ci"))
import vs_configured_host as host
import vs_host_pypi as pypi
import refresh_vs_host_pypi_lock as refresh_lock


class ConfiguredHostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "checkout"
        self.cache = Path(self.tmp.name) / "cache"
        self.builder = "sha256:" + "a" * 64
        self.debs = "target/debs/trixie"
        self.package = self.debs + "/sonic-device-data_1.0_all.deb"
        self.wheel = "target/python-wheels/trixie/example-1.0-py3-none-any.whl"
        self.cfg = {"debs_path": self.debs, "TARGET_MACHINE": "vs", "ENABLE_REDIS_WRITE_PROTECTION": "n"}
        for name in host.SOURCES:
            if name in (host.DRIVER, host.COMMON, host.DRIVER.with_suffix(".bzl")):
                dest = self.repo / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, dest)
            elif (ROOT / name).is_dir():
                self.put(Path(name) / "example", str(name))
            else:
                self.put(name, str(name))
        self.put(host.PRODUCER, """#!/bin/bash
set -eu
test -z "${PASSWORD:-}${SONIC_IMAGE_VERSION:-}"
case "${ENABLE_REDIS_WRITE_PROTECTION:-}" in
    y|n) ;;
    *) echo "ENABLE_REDIS_WRITE_PROTECTION must be y or n" >&2; exit 1 ;;
esac
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
mkdir -p "$root/etc/sonic" "$root/usr/share/sonic/redis-auth"
echo vs-configured-host-v1 > "$root/etc/sonic/.vs-configured-host-v1"
echo vs-host-base-v1 > "$root/etc/sonic/.vs-host-base-v1"
echo "$ENABLE_REDIS_WRITE_PROTECTION" > "$root/usr/share/sonic/redis-auth/build-enabled"
cp target/debs/trixie/sonic-device-data_1.0_all.deb "$root/package"
mksquashfs "$root" "$2" -noappend -processors 1 >/dev/null
""")
        (self.repo / host.PRODUCER).chmod(0o755)
        self.put(host.BASE, "sealed host base")
        self.put(host.BASE_RECEIPT, json.dumps({"builder": self.builder, "outputs": {
            "image": host.fingerprint(self.repo / host.BASE)}}))
        self.put(self.package, "version-one")
        self.put(self.wheel, "local wheel")
        self.release("release-a")

    def put(self, name, data):
        dest = self.repo / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(data)

    def release(self, version):
        self.put("sonic_debian_extension.sh", "install $debs_path/openssh-client_*.deb" +
                 host.BOUNDARY + "docker tag image:latest image:" + version + "\n")

    def key(self):
        return host.identity(self.repo, self.cfg, self.builder, [self.package, self.wheel])

    def test_offline_wheelhouse_includes_pyangbind_transient_dependency(self):
        constraints = ROOT / pypi.CONSTRAINTS
        archives = list(pypi.archives(pypi.LOCK, constraints))
        self.assertIn("enum34-1.1.10-py3-none-any.whl", [filename for filename, _, _ in archives])
        without_enum = self.repo / "incomplete.lock"
        without_enum.write_text("\n".join(line for line in pypi.LOCK.read_text().splitlines()
                                          if not line.startswith("enum34==")))
        with self.assertRaisesRegex(ValueError, "missing transient.*enum34"):
            list(pypi.archives(without_enum, constraints))

    def test_lock_refresh_follows_host_pin_upgrades(self):
        files = "https://files.pythonhosted.org/packages/00"
        lock = self.repo / "vs_host_pypi.lock"
        lock.write_text(refresh_lock.HEADER + "".join(
            f"{requirement} {digest * 64} {files}/{filename}\n" for requirement, digest, filename in (
                ("bitarray==1.0", "a", "bitarray-1.0.tar.gz"),
                ("enum34==1.1.10", "b", "enum34-1.1.10-py3-none-any.whl"),
                ("telnetlib3==1.0", "c", "telnetlib3-1.0-py3-none-any.whl"))))
        constraints = self.repo / "versions-py3"
        constraints.write_text("bitarray==9.0\nsix==1.17.0\n")
        url = "https://files.pythonhosted.org/packages/aa/bitarray-9.0"
        releases = [
            {"filename": "bitarray-9.0.tar.gz", "packagetype": "sdist", "url": url + ".tar.gz",
             "digests": {"sha256": "1" * 64}},
            {"filename": "bitarray-9.0-cp313-cp313-musllinux_1_2_x86_64.whl", "packagetype": "bdist_wheel",
             "url": url + "-musl.whl", "digests": {"sha256": "2" * 64}},
            {"filename": "bitarray-9.0-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
             "packagetype": "bdist_wheel", "url": url + "-cp313-manylinux_2_17_x86_64.whl",
             "digests": {"sha256": "3" * 64}},
            {"filename": "bitarray-9.0-cp313-cp313-manylinux_2_99_x86_64.whl", "packagetype": "bdist_wheel",
             "url": url + "-glibc299.whl", "digests": {"sha256": "4" * 64}},
        ]
        fetched = []

        def fetch(name, version):
            fetched.append(f"{name}=={version}")
            return releases

        changes = refresh_lock.refresh(lock, constraints, fetch)
        self.assertEqual(fetched, ["bitarray==9.0"])
        self.assertIn(f"bitarray==9.0 {'3' * 64} {url}-cp313-manylinux_2_17_x86_64.whl", lock.read_text())
        self.assertNotIn("telnetlib3==", lock.read_text())
        self.assertEqual(len(changes), 2)
        self.assertEqual(refresh_lock.refresh(lock, constraints, fetch), [])
        self.assertEqual(fetched, ["bitarray==9.0"])

    def test_lock_refresh_selects_archives_like_pip(self):
        ranks = refresh_lock.supported_tags()

        def archive(filename, requires_python=None):
            return {"filename": filename, "requires_python": requires_python, "url": filename,
                    "packagetype": "sdist" if filename.endswith(".tar.gz") else "bdist_wheel"}

        newer_python = [archive("pkg-1.0-py3-none-any.whl", ">=3.14"), archive("pkg-1.0.tar.gz", ">=3.8, <4")]
        self.assertEqual(refresh_lock.select_archive(newer_python, ranks)["filename"], "pkg-1.0.tar.gz")
        self.assertIsNone(refresh_lock.select_archive([archive("pkg-1.0.tar.gz", "~=3.14.0")], ranks))
        rebuilt = [archive(f"pkg-1.0{build}-cp313-cp313-manylinux_2_17_x86_64.whl") for build in ("-2", "", "-10")]
        self.assertEqual(refresh_lock.select_archive(rebuilt, ranks)["filename"],
                         "pkg-1.0-10-cp313-cp313-manylinux_2_17_x86_64.whl")
        for spec, supported in (("!=3.13.*", False), ("==3.*", True), (">3.13", True), ("<=3.13.4", False)):
            with self.subTest(spec=spec):
                self.assertEqual(refresh_lock.python_supported(spec), supported)

    def test_stock_fips_and_local_containers_preserve_release_independence(self):
        env = dict(self.cfg, RFS_SPLIT_FIRST_STAGE="n", RFS_SPLIT_LAST_STAGE="y", DOCKER_LOAD_ON_BOOT="y",
                   INCLUDE_FIPS="y", enable_organization_extensions="y", SONIC_IMAGE_VERSION="A", PASSWORD="secret",
                   sonic_local_packages="docker-macsec.gz|target/docker-macsec.gz||y "
                                        "docker-dhcp-relay.gz|target/docker-dhcp-relay.gz||y")
        with patch.object(host, "stage_options"):  # The first stage has separate eligibility tests.
            cfg = host.options(self.repo, env)
            self.assertEqual(cfg["INCLUDE_FIPS"], "y")
            self.assertNotIn("PASSWORD", cfg)
            self.assertEqual(cfg, host.options(self.repo, dict(env, SONIC_IMAGE_VERSION="B")))
            with self.assertRaisesRegex(ValueError, "custom local image"):
                host.options(self.repo, dict(env, sonic_local_packages="custom.gz|target/custom.gz||y"))
            for template in ("constants.yml.overlay.j2", "init_cfg_organization.j2"):
                with self.subTest(template=template):
                    path = Path("files/build_templates") / template
                    self.put(path, "site data")
                    with self.assertRaisesRegex(ValueError, "site-specific"):
                        host.options(self.repo, env)
                    (self.repo / path).unlink()

    def test_input_closure_and_release_boundary(self):
        before = self.key()
        self.release("release-b")
        self.assertEqual(self.key(), before)
        self.put(self.debs + "/openssh-client_10_amd64.deb", "sibling globbed by the shell")
        self.assertNotEqual(self.key(), before)
        (self.repo / self.debs / "openssh-client_10_amd64.deb").unlink()
        self.put(self.wheel, "mutated wheel")
        self.assertNotEqual(self.key(), before)
        self.put(self.wheel, "local wheel")
        self.put(host.BASE, "changed base without receipt")
        with self.assertRaisesRegex(ValueError, "host-base receipt"):
            self.key()

    def test_bazel_device_tar_replaces_the_deb_in_the_host_identity(self):
        env = dict(self.cfg, RFS_SPLIT_FIRST_STAGE="n", RFS_SPLIT_LAST_STAGE="y", DOCKER_LOAD_ON_BOOT="y",
                   installer_device_data_tar=host.DEVICE_TAR)
        with patch.object(host, "stage_options"):
            cfg = host.options(self.repo, env)
        self.assertEqual(cfg["installer_device_data_tar"], host.DEVICE_TAR)
        self.put("sonic_debian_extension.sh",
                 'scripts/install_device_data.py --tar "$installer_device_data_tar"' + host.BOUNDARY)
        self.put(host.DEVICE_TAR, "selected device TAR")
        for name in host.DEVICE_REGISTRATION:
            self.put(name, name)

        def identity():
            return host.identity(self.repo, cfg, self.builder, [self.wheel])

        before = identity()
        self.assertIn(host.DEVICE_TAR, before["packages"])
        self.assertNotIn(self.package, before["packages"])
        (self.repo / self.package).unlink()
        self.assertEqual(before, identity())
        for name in (host.DEVICE_TAR, *host.DEVICE_REGISTRATION):
            with self.subTest(name=name):
                path = self.repo / name
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                self.assertNotEqual(before, identity())
                path.write_bytes(original)
        (self.repo / host.DEVICE_TAR).unlink()
        with self.assertRaises(FileNotFoundError):
            identity()

    def cache_test_binary(self):
        try:
            binary = host.bazel_binary()
            if not shutil.which("mksquashfs") or not shutil.which("unsquashfs"):
                raise FileNotFoundError("squashfs-tools required")
        except (ValueError, FileNotFoundError) as error:
            if os.getenv("SONIC_REQUIRE_CONFIGURED_HOST_TEST") == "1":
                raise
            self.skipTest(str(error))
        return binary

    def test_cache_is_keyed_on_package_bytes(self):
        binary = self.cache_test_binary()

        def build():
            return host.cached_build(self.repo, self.cache, binary, self.key(), [self.package, self.wheel])

        with patch.dict(os.environ, {"PASSWORD": "private", "SONIC_IMAGE_VERSION": "release-a"}):
            cold = build()
        self.release("release-b")
        (self.repo / host.IMAGE).unlink()
        warm = build()
        self.assertFalse(cold["cache_hit"])
        self.assertTrue(warm["cache_hit"])
        self.assertEqual(cold["outputs"], warm["outputs"])
        self.assertEqual(cold["identity_sha256"], warm["identity_sha256"])
        self.put(self.package, "version-two")
        changed = build()
        self.assertFalse(changed["cache_hit"])
        self.assertNotEqual(changed["identity_sha256"], warm["identity_sha256"])
        self.assertNotEqual(changed["outputs"], warm["outputs"])
        restored = subprocess.check_output(["unsquashfs", "-processors", "1", "-cat", self.repo / host.IMAGE, "package"])
        self.assertEqual(restored, b"version-two")

    def test_cache_preserves_redis_write_protection_mode(self):
        binary = self.cache_test_binary()
        prerequisites = [self.package, self.wheel]
        env = dict(self.cfg, RFS_SPLIT_FIRST_STAGE="n", RFS_SPLIT_LAST_STAGE="y", DOCKER_LOAD_ON_BOOT="y")
        marker = "usr/share/sonic/redis-auth/build-enabled"
        keys = {}

        for mode in ("y", "n", "y", "n"):
            with patch.object(host, "stage_options"):
                cfg = host.options(self.repo, dict(env, ENABLE_REDIS_WRITE_PROTECTION=mode))
            inputs = host.identity(self.repo, cfg, self.builder, prerequisites)
            result = host.cached_build(self.repo, self.cache, binary, inputs, prerequisites)
            self.assertEqual(result["cache_hit"], mode in keys, mode)
            key = result["identity_sha256"]
            self.assertEqual(key, keys.setdefault(mode, key), mode)
            restored = subprocess.check_output(["unsquashfs", "-processors", "1", "-cat",
                                                self.repo / host.IMAGE, marker])
            self.assertEqual(restored, (mode + "\n").encode())
            (self.repo / host.IMAGE).unlink()
        self.assertNotEqual(keys["y"], keys["n"])


if __name__ == "__main__":
    unittest.main()
