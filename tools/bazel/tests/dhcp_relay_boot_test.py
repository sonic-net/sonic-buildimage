"""Exercise global boot failures and isolated DHCPv4 relay readiness."""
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


GUARD = SCRIPT.parents[3] / "dockers/docker-dhcp-relay/start_dhcp4relay.sh"
DATABASE_TEMPLATE = SCRIPT.parents[3] / "files/build_templates/docker_image_ctl.j2"
if len(sys.argv) > 2 and Path(sys.argv[1]).name == "start_dhcp4relay.sh":
    GUARD = Path(sys.argv.pop(1))
    DATABASE_TEMPLATE = Path(sys.argv.pop(1))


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

    def test_ordinary_database_boot_propagates_general_migration_failure(self):
        source = DATABASE_TEMPLATE.read_text()
        source = source.split("# this is not a first time boot to a new image.", 1)[1]
        source = source.split('\n            fi', 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            migrator = Path(directory) / "migrator"
            migrator.write_text("#!/bin/sh\nexit 17\n")
            migrator.chmod(0o700)
            source = source.replace("/usr/local/bin/db_migrator.py", str(migrator))
            command = 'boot_database() {\n' + source + '\n}\nboot_database'
            result = subprocess.run(["bash", "-c", command], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("CONFIG_DB_INITIALIZED", result.stdout)

    def test_relay_migration_failure_does_not_fail_global_setup(self):
        function = re.search(r"do_dhcp_relay_migration\(\)\n\{.*?\n\}", SCRIPT.read_text(), re.DOTALL).group()
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "native-only"
            marker.touch()
            migrator = Path(directory) / "migrator"
            migrator.write_text("#!/bin/sh\nprintf '%s\n' \"$*\"\nexit 17\n")
            migrator.chmod(0o700)
            function = function.replace("/usr/share/sonic/dhcpv4-relay-native-only", str(marker))
            function = function.replace("/usr/local/bin/db_migrator.py", str(migrator))
            command = ("sonic-db-cli() { printf '%s\n' \"$*\"; }\nlogger() { :; }\n"
                       + function + "\nNUM_ASIC=2\ndo_dhcp_relay_migration\necho unrelated-services-ready\n")
            result = subprocess.run(["bash", "-c", command], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("unrelated-services-ready", result.stdout)
            for prefix in ("", "-n asic0 ", "-n asic1 "):
                self.assertIn(prefix + "STATE_DB HMSET DHCP_RELAY_MIGRATION|STATE state pending", result.stdout)
                self.assertIn(prefix + "STATE_DB HMSET DHCP_RELAY_MIGRATION|STATE state failed", result.stdout)

    def test_native_start_requires_current_boot_readiness(self):
        source = GUARD.read_text().replace("exec /usr/sbin/dhcp4relay", "echo relay-started")
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        with tempfile.TemporaryDirectory() as directory:
            cli = Path(directory) / "sonic-db-cli"
            cli.write_text('#!/bin/bash\ncase "$*" in\n*" boot_id") echo "$TEST_BOOT";;\n'
                           '*" state") echo "$TEST_STATE";;\n*" error") echo "invalid source_interface";;\nesac\n')
            cli.chmod(0o700)
            for state, migrated_boot, ready in (("ready", boot_id, True), ("ready", "previous-boot", False),
                                                ("pending", boot_id, False), ("failed", boot_id, False),
                                                ("", "", False)):
                with self.subTest(state=state, boot=migrated_boot):
                    result = subprocess.run(["bash", "-c", source, "guard", "-u", "Loopback0"],
                                            env={"PATH": directory + ":/usr/bin:/bin",
                                                 "TEST_BOOT": migrated_boot, "TEST_STATE": state},
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, ready, result.stderr)
                    self.assertEqual("relay-started -u Loopback0" in result.stdout, ready)

    def test_restored_readiness_cannot_pass_during_boot_id_update(self):
        source = GUARD.read_text().replace("exec /usr/sbin/dhcp4relay", "echo relay-started")
        with tempfile.TemporaryDirectory() as directory:
            cli = Path(directory) / "sonic-db-cli"
            phase = Path(directory) / "phase"
            # Migration begins between the two reads. Reading state before
            # boot_id would combine the old ready state with the new boot ID.
            cli.write_text(
                '#!/bin/bash\n'
                'if [[ ! -f "$TEST_PHASE" ]]; then\n'
                '  touch "$TEST_PHASE"\n'
                '  case "$*" in *" boot_id") echo previous-boot;; *" state") echo ready;; esac\n'
                'else\n'
                '  case "$*" in *" boot_id") cat /proc/sys/kernel/random/boot_id;; '
                '*" state") echo pending;; esac\n'
                'fi\n')
            cli.chmod(0o700)
            result = subprocess.run(["bash", "-c", source],
                                    env={"PATH": directory + ":/usr/bin:/bin", "TEST_PHASE": str(phase)},
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("relay-started", result.stdout)


    def test_boot_failure_reaches_systemd(self):
        tail = SCRIPT.read_text().split("### Execution starts here ###", 1)[1]
        result = subprocess.run(["bash", "-c", "boot_config() { return 17; }\n" + tail,
                                 "test-config-setup", "boot"],
                                env={"PATH": "/usr/bin:/bin", "PLATFORM": "isc-removal-unit-test"},
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
