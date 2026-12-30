"""The host lock holds Debian's version of each package Debian installs (files/host-python/provided.txt)."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
import host_python_requires as host


class ProvidedTest(unittest.TestCase):
    def test_provided_matches_debian_versions(self):
        self.assertEqual(host.PROVIDED.read_text(), host.provided(), "run scripts/host_python_requires.py")


if __name__ == "__main__":
    unittest.main()
