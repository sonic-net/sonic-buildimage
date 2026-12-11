import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


CHECKER = Path(__file__).resolve().with_name("hwsku_json_checker")


class HwskuJsonCheckerTest(unittest.TestCase):
    def run_checker(self, **attributes):
        port = {"default_brkout_mode": "1x100G", **attributes}
        with TemporaryDirectory() as tmp:
            hwsku = Path(tmp) / "hwsku.json"
            hwsku.write_text(json.dumps({"interfaces": {"Ethernet0": port}}))
            return subprocess.run(
                [sys.executable, str(CHECKER), str(hwsku)],
                capture_output=True, text=True,
            )

    def test_link_training_is_optional(self):
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_link_training_accepts_on_and_off(self):
        for value in ("on", "off"):
            with self.subTest(value=value):
                result = self.run_checker(link_training=value)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_link_training_rejects_other_strings(self):
        for value in ("true", "false", "ON", "OFF", "enabled", "auto", " on", "off ", "on|off"):
            with self.subTest(value=value):
                result = self.run_checker(link_training=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("link_training must be on or off", result.stdout)

    def test_link_training_rejects_empty_and_nonstring_values(self):
        for value in ("", None, True, False, 0, 1, ["on"], {"mode": "on"}):
            with self.subTest(value=value):
                result = self.run_checker(link_training=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("link_training", result.stdout)


if __name__ == "__main__":
    unittest.main()
