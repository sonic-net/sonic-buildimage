import importlib.util
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

MODULE_PATH = Path(__file__).parents[1] / "scripts" / "preflight_modules.py"
SPEC = importlib.util.spec_from_file_location("preflight_modules", MODULE_PATH)
pm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pm)

REL = "6.99.0-test"


class ModulesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def tree(self, loaded=(), builtin=(), dep=(), sys_module=(), libdir=True):
        def w(rel, text):
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        w("proc/modules", "".join("%s 16384 0 - Live 0x0\n" % m for m in loaded))
        if libdir:
            w("lib/modules/%s/modules.builtin" % REL, "".join("kernel/net/%s.ko\n" % m for m in builtin))
            w("lib/modules/%s/modules.dep" % REL, "".join("kernel/net/%s.ko.zst: \n" % m for m in dep))
        for m in sys_module:
            os.makedirs(os.path.join(self.root, "sys/module", m))

    def states(self, required=("ip_tables", "iptable_nat")):
        return pm.module_states(list(required), REL, self.root)

    def test_loaded_module(self):
        self.tree(loaded=["ip_tables", "iptable_nat"])
        self.assertEqual(set(self.states().values()), {pm.LOADED})

    def test_hyphen_and_underscore_are_the_same_module(self):
        self.tree(dep=["iptable-nat"])
        self.assertEqual(self.states()["iptable_nat"], pm.AVAILABLE)

    def test_builtin_counts_as_loaded(self):
        self.tree(builtin=["ip_tables"], loaded=["iptable_nat"])
        self.assertEqual(self.states()["ip_tables"], pm.LOADED)

    def test_sysfs_entry_counts_as_loaded(self):
        self.tree(sys_module=["ip_tables", "iptable_nat"])
        self.assertEqual(set(self.states().values()), {pm.LOADED})

    def test_available_but_not_loaded(self):
        self.tree(loaded=["ip_tables"], dep=["iptable_nat"])
        self.assertEqual(self.states(), {"ip_tables": pm.LOADED, "iptable_nat": pm.AVAILABLE})

    def test_missing_from_kernel(self):
        self.tree(loaded=["ip_tables"])
        self.assertEqual(self.states()["iptable_nat"], pm.MISSING)

    def test_missing_module_tree_is_unknown_not_missing(self):
        self.tree(loaded=["ip_tables"], libdir=False)
        self.assertEqual(self.states(), {"ip_tables": pm.LOADED, "iptable_nat": pm.UNKNOWN})

    def run_main(self, *extra):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = pm.main(["--root", self.root, "--release", REL, *extra])
        return rc, out.getvalue()

    def test_available_failure_says_how_to_fix_it(self):
        self.tree(loaded=pm.REQUIRED[:2], dep=["iptable_filter"])
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("sudo modprobe -a iptable_filter", out)
        self.assertIn("/etc/modules-load.d/", out)
        self.assertIn("SONIC_SKIP_PREFLIGHT=y", out)

    def test_several_modules_use_modprobe_dash_a(self):
        # Plain "modprobe a b" loads only a and passes b as a parameter.
        self.tree(loaded=pm.REQUIRED[:1], dep=["iptable_nat", "iptable_filter"])
        rc, out = self.run_main()
        self.assertIn("sudo modprobe -a iptable_nat iptable_filter", out)

    def test_unknown_failure_mentions_reboot(self):
        self.tree(libdir=False)
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("Reboot", out)

    def test_warn_only_exits_zero(self):
        self.tree()
        self.assertEqual(self.run_main("--warn-only")[0], 0)

    def test_all_loaded_exits_zero_and_prints_no_advice(self):
        self.tree(loaded=pm.REQUIRED)
        rc, out = self.run_main()
        self.assertEqual(rc, 0)
        self.assertNotIn("modprobe", out)


if __name__ == "__main__":
    unittest.main()
