import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tools.bazel.ci.check_registry_sources import SONIC, check_buildimage_sources, check_config, check_lock


class RegistrySourcesTest(unittest.TestCase):
    def setUp(self):
        self.url = f"{SONIC}/main/modules/rules_go/0.65.0.sonic.3/source.json"
        self.source = {"url": "https://github.com/bazel-contrib/rules_go/archive/v0.65.0.zip"}
        self.lock = {"registryFileHashes": {}, "moduleExtensions": {}}

    def run_check(self):
        data = json.dumps(self.source).encode()
        self.lock["registryFileHashes"][self.url] = hashlib.sha256(data).hexdigest()
        return check_lock(self.lock, lambda url: data)

    def test_official_registry_and_upstream_archive(self):
        self.assertEqual(self.run_check(), 1)

    def test_negative_lookup_in_personal_registry(self):
        self.lock["registryFileHashes"][self.url.replace("sonic-net", "securely1g")] = "not found"
        with self.assertRaisesRegex(ValueError, "unexpected registry"):
            self.run_check()

    def test_unused_registry_in_config(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / ".bazelrc"
            config.write_text(f"common --registry={SONIC}/main\ncommon --registry https://bcr.bazel.build/\n")
            self.assertEqual(check_config(config), [f"{SONIC}/main", "https://bcr.bazel.build"])
            config.write_text(config.read_text() + "common --registry=https://example.org/fallback\n")
            with self.assertRaisesRegex(ValueError, "unexpected configured registry"):
                check_config(config)

    def test_personal_fallback_or_extension(self):
        for container in [self.source, self.lock["moduleExtensions"]]:
            with self.subTest(container=container):
                container["mirror_urls"] = ["https://api.github.com/repos/Securely1g/p4/releases"]
                with self.assertRaisesRegex(ValueError, "personal source"):
                    self.run_check()
                del container["mirror_urls"]

    def test_changed_manifest(self):
        self.lock["registryFileHashes"][self.url] = "a" * 64
        with self.assertRaisesRegex(ValueError, "manifest changed"):
            check_lock(self.lock, lambda url: b"{}")

    def test_policy_receives_only_verified_sonic_manifests(self):
        data = json.dumps(self.source).encode()
        digest = hashlib.sha256(data).hexdigest()
        self.lock["registryFileHashes"] = {
            self.url: digest,
            "https://bcr.bazel.build/modules/platforms/1.0.0/source.json": digest,
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "sonic.json"
            self.assertEqual(check_lock(self.lock, lambda _: data, sonic_manifests=output), 2)
            self.assertEqual(json.loads(output.read_text()), [{"module": "rules_go", "source": self.source}])
            output.unlink()
            self.lock["registryFileHashes"][self.url] = "0" * 64
            with self.assertRaisesRegex(ValueError, "manifest changed"):
                check_lock(self.lock, lambda _: data, sonic_manifests=output)
            self.assertFalse(output.exists())


class BuildimageSourceDriftTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.checkout = Path(directory.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.fileMode", "true")
        self.package = self.checkout / "src/bash"
        self.patch = self.package / "patches/plugin.patch"
        self.patch.parent.mkdir(parents=True)
        (self.patch.parent / "series").write_text("plugin.patch\n")
        self.patch.write_text("original patch\n")
        self.pin = self.commit()

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.checkout), "-c", "core.hooksPath=/dev/null",
             "-c", "commit.gpgSign=false", *args], text=True,
        ).strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "Update fixture")
        return self.git("rev-parse", "HEAD")

    def manifest(self, name="bash", path="src/bash", pin=None):
        pin = pin or self.pin
        return {"module": name, "source": {
            "url": f"https://codeload.github.com/sonic-net/sonic-buildimage/tar.gz/{pin}",
            "strip_prefix": f"sonic-buildimage-{pin}/{path}",
            "overlay": {"BUILD.bazel": "sha256-kmBCQyKWitwzolnEYF2nJPjhV2OC5QekmoE9cEwdNHQ="},
        }}

    def test_different_pins_and_unrelated_changes(self):
        nested = self.checkout / "src/tacacs/pam"
        nested.mkdir(parents=True)
        (nested / "Makefile").write_text("all:\n")
        newer_pin = self.commit()
        (self.checkout / "README").write_text("unrelated change\n")
        self.commit()
        pam = self.manifest("pam-tacplus", "src/tacacs/pam", newer_pin)
        pam["source"]["url"] = f"https://github.com/sonic-net/sonic-buildimage/archive/{newer_pin}.tar.gz"
        external = {"module": "rules_go", "source": {"url": "https://github.com/bazel-contrib/rules_go/archive/v0.65.0.zip"}}
        self.assertEqual(check_buildimage_sources([self.manifest(), pam, external], self.checkout), 2)

    def test_detects_changes_to_contents_membership_and_executable_mode(self):
        for change in ("edit", "add", "remove", "chmod"):
            with self.subTest(change=change):
                self.git("checkout", "-q", "--detach", self.pin)
                if change == "edit":
                    self.patch.write_text("updated patch\n")
                elif change == "add":
                    (self.patch.parent / "new.patch").write_text("new patch\n")
                elif change == "remove":
                    self.patch.unlink()
                else:
                    self.patch.chmod(0o755)
                self.commit()
                with self.assertRaisesRegex(ValueError, "bash"):
                    check_buildimage_sources([self.manifest()], self.checkout)

    def test_snapshot_in_mirror_is_checked(self):
        entry = self.manifest()
        source = entry["source"]
        source["mirror_urls"] = [source["url"]]
        source["url"] = "https://mirror.example.org/bash.tar.gz"
        self.assertEqual(check_buildimage_sources([entry], self.checkout), 1)
        self.patch.write_text("edited since the mirrored snapshot\n")
        self.commit()
        manifest = json.dumps(source).encode()
        url = f"{SONIC}/main/modules/bash/5.2.37.sonic.4/source.json"
        lock = {"registryFileHashes": {url: hashlib.sha256(manifest).hexdigest()}, "moduleExtensions": {}}
        with self.assertRaisesRegex(ValueError, "bash"):
            check_lock(lock, lambda _: manifest, buildimage_checkout=self.checkout)

    def test_primary_and_mirror_must_name_the_same_snapshot(self):
        (self.checkout / "README").write_text("second commit, same source tree\n")
        newer_pin = self.commit()
        entry = self.manifest()
        entry["source"]["mirror_urls"] = [self.manifest(pin=newer_pin)["source"]["url"]]
        with self.assertRaisesRegex(ValueError, "different commits"):
            check_buildimage_sources([entry], self.checkout)

    def test_invalid_pin_or_subtree_fails_closed(self):
        good = self.manifest()["source"]
        for replacement in (
            {"url": good["url"].replace(self.pin, "main")},
            {"strip_prefix": f"sonic-buildimage-{'f' * 40}/src/bash"},
            {"strip_prefix": f"sonic-buildimage-{self.pin}/src/../src/bash"},
            {"strip_prefix": f"sonic-buildimage-{self.pin}/src/absent"},
            {"strip_prefix": f"sonic-buildimage-{self.pin}/src/bash/patches/plugin.patch"},
            {"strip_prefix": ""},
        ):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                check_buildimage_sources([{"module": "bash", "source": {**good, **replacement}}], self.checkout)
