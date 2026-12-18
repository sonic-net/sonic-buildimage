"""Exercise Linux watchdog semantics using fake sysfs and ioctl; no hardware I/O."""

import array
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sonic_platform_pddf_base import pddf_watchdog


class PddfWatchdogTest(unittest.TestCase):
    module = pddf_watchdog

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.device = self.root / "watchdog0"
        self.device.mkdir()
        self.state("inactive")
        (self.device / "identity").write_text("iTCO_wdt\n")
        self.path = patch.object(self.module.PddfWatchdog, "SYSFS", self.root)
        self.path.start()
        self.addCleanup(self.path.stop)
        self.open = self.mock(self.module.os, "open", return_value=123)
        self.close = self.mock(self.module.os, "close")
        self.ioctl = self.mock(self.module.fcntl, "ioctl", side_effect=self.kernel)

    def mock(self, target, name, **kwargs):
        replacement = patch.object(target, name, **kwargs)
        self.addCleanup(replacement.stop)
        return replacement.start()

    def state(self, value):
        (self.device / "state").write_text(value)

    def kernel(self, fd, operation, value, mutate=None):
        self.assertEqual(fd, 123)
        if operation == self.module.PddfWatchdog.WDIOC_SETTIMEOUT:
            self.assertIsInstance(value, array.array)
            self.assertEqual(value.itemsize, 4)
            value[0] = ((value[0] + 9) // 10) * 10
            self.state("active")
        elif operation == self.module.PddfWatchdog.WDIOC_SETOPTIONS:
            self.assertEqual(value.itemsize, 4)
            self.assertEqual(value[0], 1)
            self.state("inactive")

    def test_real_kernel_state_and_optional_timeleft(self):
        self.state("active")
        (self.device / "timeleft").write_text("27\n")
        device = self.module.PddfWatchdog()
        self.assertTrue(device.is_armed())
        self.assertEqual(device.get_remaining_time(), 27)
        (self.device / "timeleft").unlink()
        self.assertEqual(device.get_remaining_time(), -1)
        self.open.assert_not_called()

    def test_arm_uses_actual_timeout_and_disarm_is_idempotent(self):
        device = self.module.PddfWatchdog()
        self.assertEqual(device.arm(61), 70)
        self.assertTrue(device.is_armed())
        self.assertTrue(device.disarm())
        self.close.assert_called_once_with(123)
        count = self.ioctl.call_count
        self.assertTrue(device.disarm())
        self.assertEqual(self.ioctl.call_count, count)

    def test_invalid_or_unavailable_device_never_reports_success(self):
        device = self.module.PddfWatchdog()
        for value in (0, -1, True, 1.5, "30", 2**31):
            self.assertEqual(device.arm(value), -1)
        self.open.assert_not_called()
        self.open.side_effect = PermissionError("denied")
        self.assertEqual(device.arm(30), -1)
        self.state("active")
        self.assertFalse(device.disarm())
        (self.device / "identity").write_text("unrelated_driver")
        with self.assertRaises(RuntimeError):
            self.module.PddfWatchdog()

    def test_ioctl_failure_or_short_timeout_disables_opened_device(self):
        for result in (OSError("unsupported"), 10):
            self.state("inactive")
            device = self.module.PddfWatchdog()

            def ioctl(fd, op, values, mutate=None):
                if op == device.WDIOC_SETTIMEOUT:
                    self.state("active")
                    if isinstance(result, OSError):
                        raise result
                    values[0] = result
                else:
                    return self.kernel(fd, op, values, mutate)

            self.ioctl.side_effect = ioctl
            self.assertEqual(device.arm(60), -1)
            self.assertFalse(device.is_armed())
            self.assertIsNone(device._fd)

    def test_nowayout_and_unknown_state_do_not_fake_success(self):
        self.state("active")
        device = self.module.PddfWatchdog()
        self.ioctl.side_effect = OSError("nowayout")
        self.assertFalse(device.disarm())
        self.state("unknown")
        self.assertFalse(device.is_armed())
        self.assertFalse(device.disarm())

    def add_device(self, name, identity):
        device = self.root / name
        device.mkdir()
        (device / "identity").write_text(identity + "\n")
        (device / "state").write_text("inactive\n")
        return device

    def test_platform_selects_identity_instead_of_device_order(self):
        self.add_device("watchdog2", "wdat_wdt")
        self.add_device("watchdog10", "wdat_wdt")
        with self.assertRaisesRegex(RuntimeError, "Multiple"):
            self.module.PddfWatchdog()
        device = self.module.PddfWatchdog(identity="iTCO_wdt")
        self.assertEqual(device._path, "/dev/watchdog0")
        with self.assertRaisesRegex(RuntimeError, "Multiple"):
            self.module.PddfWatchdog(identity="wdat_wdt")
        device = self.module.PddfWatchdog(identity="wdat_wdt", device="watchdog2")
        self.assertEqual(device._path, "/dev/watchdog2")
        self.assertEqual(self.module.PddfWatchdog(device="watchdog10")._path,
                         "/dev/watchdog10")
        self.open.assert_not_called()

    def test_explicit_identity_allows_another_linux_driver(self):
        self.device = self.add_device("watchdog1", "another_driver")
        device = self.module.PddfWatchdog(identity="another_driver")
        self.assertEqual(device.arm(30), 30)
        self.assertTrue(device.disarm())

    def test_missing_or_unreadable_state_returns_bool_but_disarm_fails(self):
        device = self.module.PddfWatchdog()
        (self.device / "state").unlink()
        self.assertIs(device.is_armed(), False)
        self.assertEqual(device.get_remaining_time(), -1)
        self.assertFalse(device.disarm())
        self.open.assert_not_called()
        with patch.object(Path, "read_text", side_effect=PermissionError):
            self.assertIs(device.is_armed(), False)
            self.assertFalse(device.disarm())
        self.open.assert_not_called()

    def test_missing_hardware_is_reported_without_opening_device(self):
        (self.device / "identity").unlink()
        with self.assertRaisesRegex(RuntimeError, "No supported"):
            self.module.PddfWatchdog()
        self.open.assert_not_called()

    def test_selected_device_must_match_driver_and_exist(self):
        self.add_device("watchdog1", "wdat_wdt")
        for selection in ({"device": "watchdog9"},
                          {"identity": "wdat_wdt", "device": "watchdog0"}):
            with self.assertRaisesRegex(RuntimeError, "No supported"):
                self.module.PddfWatchdog(**selection)
        self.open.assert_not_called()

    def test_unsupported_operation_on_explicit_driver_reports_failure(self):
        self.device = self.add_device("watchdog1", "another_driver")
        device = self.module.PddfWatchdog(identity="another_driver")
        self.ioctl.side_effect = OSError("operation unsupported")
        self.assertEqual(device.arm(30), -1)
        self.assertFalse(device.disarm())

    def test_existing_subclass_reads_armed_state_across_instances(self):
        class LegacyAdapter(self.module.PddfWatchdog):
            def __init__(self):
                super().__init__()
                self.timeout = 180

        owner = LegacyAdapter()
        self.assertEqual(owner.arm(61), 70)
        self.assertEqual(owner.timeout, 70)
        owner._close()

        (self.device / "timeleft").write_text("55\n")
        self.open.reset_mock()
        self.ioctl.reset_mock()
        reader = LegacyAdapter()
        self.assertTrue(reader.is_armed())
        self.assertEqual(reader.get_remaining_time(), 55)
        self.open.assert_not_called()
        self.ioctl.assert_not_called()
        self.assertTrue(reader.disarm())
        self.assertFalse(reader.is_armed())

    def test_disable_ioctl_success_requires_inactive_kernel_state(self):
        self.state("active")
        device = self.module.PddfWatchdog()
        self.ioctl.side_effect = None
        self.assertFalse(device.disarm())
