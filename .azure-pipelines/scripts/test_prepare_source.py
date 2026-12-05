"""Network-free regression tests for source package discovery."""

import importlib.util
import re
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("prepare_source.py")
spec = importlib.util.spec_from_file_location("prepare_source", SCRIPT)
prepare_source = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare_source)


class RulesDiscoveryTests(unittest.TestCase):
    def test_all_patched_dget_packages_have_resolvable_urls(self):
        root = SCRIPT.parents[2]
        packages = []
        for directory in (root / "src", root / "platform/mellanox"):
            for makefile in prepare_source._find_package_makefiles(directory):
                pkg = makefile.parent
                if (re.search(r"\bdget\b", makefile.read_text(errors="replace"))
                        and prepare_source.has_patches(pkg)):
                    packages.append(pkg)
                    with self.subTest(package=str(pkg.relative_to(root))):
                        rules = prepare_source.find_rules_mk(pkg)
                        self.assertIsNotNone(rules)
                        self.assertRegex(prepare_source.resolve_dsc_url(pkg, rules),
                                         r"^https?://[^ ]+\.dsc$")
        self.assertIn(root / "src/rsyslogd", packages)

    def test_rsyslogd_uses_rules_rsyslog(self):
        root = SCRIPT.parents[2]
        pkg = root / "src/rsyslogd"
        rules = prepare_source.find_rules_mk(pkg)
        self.assertEqual(rules, root / "rules/rsyslog.mk")
        self.assertTrue(prepare_source.has_patches(pkg))
        self.assertRegex(prepare_source.resolve_dsc_url(pkg, rules),
                         r"^https?://[^ ]+/rsyslog_[^/]+\.dsc$")

    def test_mismatched_name_uses_source_path_not_first_rules_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Makefile").touch()
            (root / "src/renamed").mkdir(parents=True)
            (root / "rules").mkdir()
            (root / "rules/other.mk").write_text(
                "$(OTHER)_SRC_PATH = $(SRC_PATH)/other\n")
            expected = root / "rules/original.mk"
            expected.write_text("$(PKG)_SRC_PATH = $(SRC_PATH)/renamed\n")
            self.assertEqual(prepare_source.find_rules_mk(root / "src/renamed"),
                             expected)


if __name__ == "__main__":
    unittest.main()
