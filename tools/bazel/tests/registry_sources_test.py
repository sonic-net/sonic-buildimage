import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tools.bazel.ci.check_registry_sources import SONIC, check_config, check_lock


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
