"""Network-free regression tests for source package discovery."""

import importlib.util
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("prepare_source.py")
spec = importlib.util.spec_from_file_location("prepare_source", SCRIPT)
prepare_source = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare_source)


class RulesDiscoveryTests(unittest.TestCase):
    def test_root_patch_git_packages_are_discovered_and_required(self):
        root = SCRIPT.parents[2]
        for rel, dest, count in (("src/tacacs/pam", "pam_tacplus", 11),
                                 ("src/rasdaemon", "rasdaemon", 1)):
            with self.subTest(package=rel):
                pkg = root / rel
                self.assertIn(pkg / "Makefile", prepare_source._find_package_makefiles(root / "src"))
                self.assertFalse(prepare_source.has_patches(pkg))
                self.assertEqual(len(prepare_source.root_patch_files(pkg)), count)
                info = prepare_source._parse_git_clone_info_via_make_n(
                    pkg, prepare_source.find_rules_mk(pkg))
                self.assertEqual(info[1], dest)
        with patch.object(prepare_source, "fetch_git_clone") as fetch:
            with patch.object(prepare_source, "run"):
                prepare_source.fetch_git_clones(root)
            fetched = [call.args[0].relative_to(root).as_posix() for call in fetch.call_args_list]
            self.assertIn("src/tacacs/pam", fetched)
            self.assertIn("src/rasdaemon", fetched)
        errors = prepare_source.validate_sources(root)
        self.assertTrue(any("src/tacacs/pam" in err for err in errors))
        self.assertTrue(any("src/rasdaemon" in err for err in errors))
        self.assertTrue(any("src/initramfs-tools" in err for err in errors))

    def test_initramfs_archive_config_is_pinned(self):
        root = SCRIPT.parents[2]
        pkg = root / "src/initramfs-tools"
        mk = (pkg / "Makefile").read_text()
        self.assertIn("INITRAMFS_TOOLS_TARBALL_SHA256", mk)
        self.assertRegex(prepare_source.resolve_make_var(
            root / "rules/initramfs-tools.mk",
            "$(INITRAMFS_TOOLS_TARBALL_URL)", extra_mk=pkg / "Makefile"),
            r"^https://[^ ]+\.tar\.gz$")
        self.assertEqual(len((pkg / "series").read_text().splitlines()), 2)

    def test_root_level_patches_apply_in_order_and_are_idempotent(self):
        patch_text = ("diff --git a/marker b/marker\n"
                      "--- a/marker\n+++ b/marker\n"
                      "@@ -1 +1 @@\n-old\n+new\n")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, source in (("src/rasdaemon", "rasdaemon"),
                                ("src/tacacs/pam", "pam_tacplus"),
                                ("src/initramfs-tools", "initramfs-tools")):
                pkg = root / rel
                (pkg / source).mkdir(parents=True)
                (pkg / source / "marker").write_text("old\n")
                (pkg / "test.patch").write_text(patch_text)
                if rel.endswith("initramfs-tools"):
                    (pkg / "series").write_text("test.patch\n")
                else:
                    (pkg / "Makefile").write_text("\tgit apply ../test.patch\n")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            for rel, source in (("src/rasdaemon", "rasdaemon"),
                                ("src/tacacs/pam", "pam_tacplus")):
                subprocess.run(["git", "init", "-q", str(root / rel / source)], check=True)
            self.assertEqual(prepare_source.apply_patches(root), [])
            self.assertEqual(prepare_source.apply_patches(root), [])
            for rel, source in (("src/rasdaemon", "rasdaemon"),
                                ("src/tacacs/pam", "pam_tacplus"),
                                ("src/initramfs-tools", "initramfs-tools")):
                self.assertEqual((root / rel / source / "marker").read_text(), "new\n")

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
