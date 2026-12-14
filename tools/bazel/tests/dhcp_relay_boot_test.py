"""Check that failed host migration cannot report a successful boot setup."""
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "files/image_config/config-setup/config-setup"
if len(sys.argv) > 1 and Path(sys.argv[1]).name == "config-setup":
    SCRIPT = Path(sys.argv.pop(1))


class MigrationFailureTest(unittest.TestCase):
    def test_migrator_failure_does_not_mark_configdb_initialized(self):
        source = SCRIPT.read_text()
        function = re.search(r"do_db_migration\(\)\n\{.*?\n\}", source, re.DOTALL).group()
        with tempfile.TemporaryDirectory() as directory:
            migrator = Path(directory) / "migrator"
            initialized = Path(directory) / "initialized"
            migrator.write_text("#!/bin/sh\nexit 17\n")
            migrator.chmod(0o700)
            function = function.replace("/usr/local/bin/db_migrator.py", str(migrator))
            command = (function + "\nset_config_db_initialized() { touch "
                       + shlex.quote(str(initialized)) + "; }\ndo_db_migration\n")
            result = subprocess.run(["bash", "-c", command], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(initialized.exists())

    def test_boot_failure_reaches_systemd(self):
        tail = SCRIPT.read_text().split("### Execution starts here ###", 1)[1]
        result = subprocess.run(["bash", "-c", "boot_config() { return 17; }\n" + tail,
                                 "test-config-setup", "boot"],
                                env={"PATH": "/usr/bin:/bin", "PLATFORM": "isc-removal-unit-test"},
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
