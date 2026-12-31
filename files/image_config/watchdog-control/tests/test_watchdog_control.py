"""Exercise timeout programming without opening a hardware watchdog."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "watchdog-control.sh"


class WatchdogControlTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sysfs = Path(self.temp.name)
        (self.sysfs / "timeout").write_text("600\n")
        (self.sysfs / "pretimeout").write_text("300\n")
        (self.sysfs / "options").write_text("0x83a0\n")
        (self.sysfs / "state").write_text("inactive\n")
        (self.sysfs / "nowayout").write_text("0\n")
        (self.sysfs / "watchdog.conf").write_text(
            "watchdog-device = /dev/watchdog-test\nwatchdog-timeout = 600\ninterval = 10\n"
        )
        (self.sysfs / "watchdog.default").write_text("run_watchdog=1\n")
        (self.sysfs / "service-state").write_text("inactive\n")
        (self.sysfs / "service-enabled").write_text("enabled\n")
        self.log = self.sysfs / "calls"

    def run_script(self, config, action="validate_watchdog_settings"):
        shell = r'''
source "$TEST_SCRIPT"
debug() { :; }
select_watchdog_device() {
    if [[ "$(get_watchdog_config identity)" == new ]]; then
        echo /dev/watchdog-new
    else
        echo /dev/watchdog-test
    fi
}
canonical_watchdog_device() { echo "$1"; }
get_watchdog_sysfs_path() {
    if [[ "$1" == /dev/watchdog-new ]]; then
        echo "$TEST_SYSFS/new"
    else
        echo "$TEST_SYSFS"
    fi
}
disarm_watchdog_device() {
    local path
    path="$(get_watchdog_sysfs_path "$1")"
    echo "disarm $1" >> "$TEST_LOG"
    [[ ! -e "$TEST_SYSFS/fail-disarm" ]] || return 1
    echo inactive > "$path/state"
}
systemctl() {
    local command="$1" path device
    case "$command" in
        is-active)
            [[ "$*" == *--quiet* ]] || cat "$TEST_SYSFS/service-state"
            [[ "$(cat "$TEST_SYSFS/service-state")" == active ]]; return ;;
        is-enabled) cat "$TEST_SYSFS/service-enabled"; return ;;
        is-failed) [[ "$(cat "$TEST_SYSFS/service-state")" == failed ]]; return ;;
        list-unit-files) return 0 ;;
    esac
    echo "systemctl $*" >> "$TEST_LOG"
    device="$(get_daemon_config_value watchdog-device)"
    path="$(get_watchdog_sysfs_path "$device")"
    case "$command" in
        stop)
            [[ ! -e "$TEST_SYSFS/fail-stop" ]] || return 1
            echo inactive > "$TEST_SYSFS/service-state"
            if [[ -e "$TEST_SYSFS/failed-disarm-once" ]]; then
                rm "$TEST_SYSFS/failed-disarm-once"
            else
                echo inactive > "$path/state"
            fi ;;
        restart|start)
            [[ "$(cat "$TEST_SYSFS/service-enabled")" != masked ]] || return 1
            if [[ -e "$TEST_SYSFS/fail-start-once" ]]; then
                rm "$TEST_SYSFS/fail-start-once"
                echo failed > "$TEST_SYSFS/service-state"
                return 1
            fi
            [[ "$*" != *--no-block* ]] || return 0
            echo active > "$TEST_SYSFS/service-state"
            if [[ ! -e "$TEST_SYSFS/fail-hardware-arm" ]]; then
                echo active > "$path/state"
            fi
            if [[ -e "$TEST_SYSFS/bad-start-pair-once" ]]; then
                rm "$TEST_SYSFS/bad-start-pair-once"
                echo 190 > "$path/timeout"
            elif [[ -e "$TEST_SYSFS/post-start-timeout" ]]; then
                cat "$TEST_SYSFS/post-start-timeout" > "$path/timeout"
            fi ;;
        disable)
            [[ ! -e "$TEST_SYSFS/fail-disable-once" ]] || {
                rm "$TEST_SYSFS/fail-disable-once"
                return 1
            }
            echo disabled > "$TEST_SYSFS/service-enabled" ;;
        enable) echo enabled > "$TEST_SYSFS/service-enabled" ;;
        unmask)
            if [[ "$(cat "$TEST_SYSFS/service-enabled")" == masked ]]; then
                echo disabled > "$TEST_SYSFS/service-enabled"
            fi ;;
        mask) echo masked > "$TEST_SYSFS/service-enabled" ;;
    esac
}
wdctl() {
    local path device
    echo "wdctl $*" >> "$TEST_LOG"
    [[ "${TEST_FAIL_WDCTL:-0}" == 0 ]] || return 1
    device="${!#}"
    path="$(get_watchdog_sysfs_path "$device")"
    while (( $# > 1 )); do
        case "$1" in
            --settimeout)
                if [[ -e "$TEST_SYSFS/round-timeout-once" ]]; then
                    rm "$TEST_SYSFS/round-timeout-once"
                    echo "$(( $2 - 1 ))" > "$path/timeout"
                else
                    echo "$2" > "$path/timeout"
                fi
                shift 2 ;;
            --setpretimeout) echo "$2" > "$path/pretimeout"; shift 2 ;;
            *) return 1 ;;
        esac
    done
}
WATCHDOG_CONFIG="$TEST_SYSFS/watchdog.conf"
WATCHDOG_DEFAULT="$TEST_SYSFS/watchdog.default"
WATCHDOG_START_WAIT=1
WATCHDOG_UTIL="$TEST_SYSFS/no-watchdogutil"
WATCHDOG_CONFIG_OVERRIDE="$TEST_CONFIG"
eval "$TEST_ACTION"
'''
        env = dict(os.environ, PLATFORM="unit-test", TEST_SCRIPT=str(SCRIPT),
                   TEST_SYSFS=str(self.sysfs), TEST_LOG=str(self.log),
                   TEST_CONFIG=json.dumps(config), TEST_ACTION=action)
        return subprocess.run(["bash", "-c", shell], env=env, text=True, capture_output=True)

    def pair(self):
        return tuple(int((self.sysfs / name).read_text()) for name in ("timeout", "pretimeout"))

    def program(self, config):
        return self.run_script(config, '''
validate_watchdog_settings && configure_watchdog_timeouts \
    "$watchdog_device" "$watchdog_timeout" "$watchdog_pretimeout" "$watchdog_sysfs_path"
''')

    def test_defaults_preserve_existing_default_timing(self):
        # Defaults must not be inferred from the current hardware values.
        (self.sysfs / "timeout").write_text("900\n")
        (self.sysfs / "pretimeout").write_text("100\n")
        result = self.program({})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pair(), (600, 300))

    def test_configured_pair_is_programmed_directly(self):
        result = self.program({"timeout": "480", "pretimeout": "300"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pair(), (480, 300))

    def test_lower_timeout_clears_previous_pretimeout_first(self):
        result = self.program({"timeout": "180", "pretimeout": "60"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pair(), (180, 60))
        self.assertEqual(self.log.read_text().splitlines(), [
            "wdctl --setpretimeout 0 /dev/watchdog-test",
            "wdctl --settimeout 180 --setpretimeout 60 /dev/watchdog-test",
        ])

    def test_zero_disables_pretimeout(self):
        result = self.program({"timeout": "180", "pretimeout": "0"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pair(), (180, 0))

    def test_unsupported_device_uses_zero_default_pretimeout(self):
        (self.sysfs / "pretimeout").unlink()
        result = self.program({})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.sysfs / "pretimeout").exists())
        self.assertEqual(self.log.read_text().strip(), "wdctl --settimeout 600 /dev/watchdog-test")

    def test_unsupported_device_rejects_nonzero_pretimeout(self):
        (self.sysfs / "pretimeout").unlink()
        result = self.run_script({"timeout": "600", "pretimeout": "1"}, "enable_linux_watchdog_service")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not support pretimeout", result.stderr)
        self.assertNotIn("systemctl stop", (self.log.read_text() if self.log.exists() else ""))

    def test_visible_attribute_without_capability_uses_zero(self):
        (self.sysfs / "options").write_text("0x8180\n")
        (self.sysfs / "pretimeout").write_text("0\n")
        result = self.program({})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pair(), (600, 0))
        self.assertEqual(self.log.read_text().strip(), "wdctl --settimeout 600 /dev/watchdog-test")

    def test_visible_attribute_without_capability_rejects_nonzero(self):
        (self.sysfs / "options").write_text("0x8180\n")
        result = self.run_script({"timeout": "600", "pretimeout": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not support pretimeout", result.stderr)
        self.assertFalse(self.log.exists())

    def test_invalid_pair_does_not_stop_daemon(self):
        for timeout, pretimeout in (("300", "300"), ("300", "301"), ("0", "0"),
                                    ("600", "-1"), ("bad", "0"), ("600", "99999999999")):
            with self.subTest(timeout=timeout, pretimeout=pretimeout):
                if self.log.exists():
                    self.log.unlink()
                result = self.run_script({"timeout": timeout, "pretimeout": pretimeout},
                                         "enable_linux_watchdog_service")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("systemctl stop", (self.log.read_text() if self.log.exists() else ""))
                self.assertEqual(self.pair(), (600, 300))

    def test_hardware_limits_are_checked_before_stop(self):
        (self.sysfs / "max_timeout").write_text("500\n")
        result = self.run_script({"timeout": "600", "pretimeout": "0"}, "enable_linux_watchdog_service")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("max_timeout", result.stderr)
        self.assertNotIn("systemctl stop", (self.log.read_text() if self.log.exists() else ""))

    def test_validation_mode_does_not_program_hardware(self):
        result = self.run_script({}, '''main --validate '{"timeout":"480","pretimeout":"300"}' ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.pair(), (600, 300))


    def make_active(self):
        (self.sysfs / "service-state").write_text("active\n")
        (self.sysfs / "state").write_text("active\n")

    def make_new_device(self):
        (self.sysfs / "new").mkdir()
        for name in ("state", "nowayout", "timeout", "pretimeout", "options"):
            (self.sysfs / "new" / name).write_text((self.sysfs / name).read_text())

    def enable(self, config=None):
        return self.run_script(config or {}, "WATCHDOG_CONFIRM_SERVICE_ACTIVATION=yes; enable_linux_watchdog_service")

    def assert_inactive(self):
        self.assertEqual((self.sysfs / "service-state").read_text().strip(), "inactive")
        self.assertEqual((self.sysfs / "state").read_text().strip(), "inactive")

    def test_all_setting_changes_reject_running_watchdog(self):
        self.make_new_device()
        self.make_active()
        original = (self.sysfs / "watchdog.conf").read_text()
        for config in ({"identity": "new"}, {"timeout": "480"}, {"pretimeout": "120"},
                       {"timeout": "180", "pretimeout": "60"}):
            with self.subTest(config=config):
                action = "main --validate " + "'" + json.dumps(config) + "'"
                result = self.run_script({}, action)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Disable the watchdog", result.stderr)
                self.assertFalse(self.log.exists())
                self.assertEqual((self.sysfs / "watchdog.conf").read_text(), original)
                self.assertEqual(self.pair(), (600, 300))

    def test_settings_reject_armed_device_without_daemon(self):
        (self.sysfs / "state").write_text("active\n")
        result = self.run_script({}, "main --validate '{}'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Disable the watchdog", result.stderr)
        self.assertFalse(self.log.exists())

    def test_settings_reject_unknown_device_state(self):
        (self.sysfs / "state").unlink()
        result = self.run_script({}, "main --validate '{}'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cannot confirm", result.stderr)
        self.assertFalse(self.log.exists())

    def test_settings_reject_transitioning_service(self):
        (self.sysfs / "service-state").write_text("activating\n")
        result = self.run_script({}, "main --validate '{}'")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.exists())

    def test_settings_reject_armed_new_device(self):
        self.make_new_device()
        (self.sysfs / "new/state").write_text("active\n")
        result = self.run_script({}, '''main --validate '{"identity":"new"}' ''')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.exists())

    def test_settings_while_disabled_do_not_touch_files_or_hardware(self):
        self.make_new_device()
        original = (self.sysfs / "watchdog.conf").read_text()
        result = self.run_script({}, '''main --validate '{"identity":"new","timeout":"480"}' ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())
        self.assertEqual((self.sysfs / "watchdog.conf").read_text(), original)
        self.assertEqual(self.pair(), (600, 300))

    def test_enable_programs_saved_settings_and_starts_daemon(self):
        result = self.enable({"timeout": "480", "pretimeout": "180"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pair(), (480, 180))
        self.assertEqual((self.sysfs / "service-state").read_text().strip(), "active")
        self.assertEqual((self.sysfs / "state").read_text().strip(), "active")
        self.assertIn("watchdog-timeout = 480", (self.sysfs / "watchdog.conf").read_text())
        self.assertNotIn("systemctl stop", self.log.read_text())

    def test_enable_already_active_is_a_noop(self):
        self.make_active()
        result = self.enable({"timeout": "480", "pretimeout": "180"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.pair(), (600, 300))

    def test_enable_new_identity_leaves_old_device_disarmed(self):
        self.make_new_device()
        result = self.enable({"identity": "new", "timeout": "480", "pretimeout": "180"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.sysfs / "state").read_text().strip(), "inactive")
        self.assertEqual(self.pair(), (600, 300))
        self.assertEqual((self.sysfs / "new/state").read_text().strip(), "active")
        self.assertEqual((self.sysfs / "new/timeout").read_text().strip(), "480")
        self.assertEqual((self.sysfs / "new/pretimeout").read_text().strip(), "180")
        self.assertIn("watchdog-device = /dev/watchdog-new", (self.sysfs / "watchdog.conf").read_text())

    def test_enable_rejects_unmanaged_armed_device(self):
        (self.sysfs / "state").write_text("active\n")
        result = self.enable()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.exists())

    def test_enable_nowayout_rejected_before_programming(self):
        (self.sysfs / "nowayout").write_text("1\n")
        result = self.enable()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("nowayout=1", result.stderr)
        self.assertFalse(self.log.exists())

    def test_startup_failure_cleans_up_without_restoring_old_timers(self):
        (self.sysfs / "fail-start-once").touch()
        result = self.enable({"timeout": "480", "pretimeout": "180"})
        self.assertNotEqual(result.returncode, 0)
        self.assert_inactive()
        self.assertEqual(self.pair(), (480, 180))
        self.assertEqual((self.sysfs / "service-enabled").read_text().strip(), "disabled")
        self.assertIn("saved settings were retained", result.stderr)
        self.assertNotIn("--settimeout 600", self.log.read_text())

    def test_start_success_without_hardware_activation_fails_and_cleans_up(self):
        (self.sysfs / "fail-hardware-arm").touch()
        result = self.enable({"timeout": "480", "pretimeout": "180"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not become active and arm", result.stderr)
        self.assert_inactive()
        self.assertEqual((self.sysfs / "service-enabled").read_text().strip(), "disabled")

    def test_invalid_effective_timeouts_after_start_trigger_cleanup(self):
        (self.sysfs / "bad-start-pair-once").touch()
        result = self.enable({"timeout": "480", "pretimeout": "300"})
        self.assertNotEqual(result.returncode, 0)
        self.assert_inactive()
        self.assertEqual((self.sysfs / "service-enabled").read_text().strip(), "disabled")

    def test_partial_programming_failure_cleans_up_armed_device(self):
        action = r'''
configure_watchdog_timeouts() {
    echo 480 > "$TEST_SYSFS/timeout"
    echo 0 > "$TEST_SYSFS/pretimeout"
    echo active > "$TEST_SYSFS/state"
    return 1
}
WATCHDOG_CONFIRM_SERVICE_ACTIVATION=yes
enable_linux_watchdog_service
'''
        result = self.run_script({"timeout": "480", "pretimeout": "180"}, action)
        self.assertNotEqual(result.returncode, 0)
        self.assert_inactive()
        self.assertEqual(self.pair(), (480, 0))
        self.assertIn("state=inactive", result.stderr)

    def test_cleanup_failure_reports_armed_device(self):
        action = r'''
configure_watchdog_timeouts() {
    echo active > "$TEST_SYSFS/state"
    touch "$TEST_SYSFS/fail-disarm"
    touch "$TEST_SYSFS/failed-disarm-once"
    return 1
}
enable_linux_watchdog_service
'''
        result = self.run_script({}, action)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cleanup failed", result.stderr)
        self.assertIn("state=active", result.stderr)

    def test_safe_driver_rounding_is_accepted(self):
        (self.sysfs / "round-timeout-once").touch()
        result = self.enable({"timeout": "321", "pretimeout": "300"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pair(), (320, 300))

    def test_keepalive_margin_boundaries(self):
        for timeout, pretimeout, accepted in ((20, 0, True), (19, 0, False),
                                             (320, 300, True), (319, 300, False)):
            with self.subTest(timeout=timeout, pretimeout=pretimeout):
                config = {"timeout": str(timeout), "pretimeout": str(pretimeout)}
                result = self.run_script({}, "main --validate '" + json.dumps(config) + "'")
                self.assertEqual(result.returncode == 0, accepted, result.stderr)
                if not accepted:
                    self.assertIn("at least twice the keepalive interval", result.stderr)
                self.assertFalse(self.log.exists())
                self.assertEqual(self.pair(), (600, 300))

    def test_keepalive_interval_comes_from_daemon_config(self):
        config = (self.sysfs / "watchdog.conf").read_text().replace(
            "interval = 10", "  interval = 15  # Custom daemon interval")
        (self.sysfs / "watchdog.conf").write_text(config)
        for timeout, accepted in ((330, True), (329, False)):
            with self.subTest(timeout=timeout):
                result = self.run_script({"timeout": str(timeout), "pretimeout": "300"})
                self.assertEqual(result.returncode == 0, accepted, result.stderr)
                if not accepted:
                    self.assertIn("(15s)", result.stderr)
                self.assertFalse(self.log.exists())

    def test_missing_or_invalid_interval_rejected_before_side_effects(self):
        original = (self.sysfs / "watchdog.conf").read_text()
        for value in (None, "", "0", "-1", "abc", "1+1", "2147483648", "99999999999"):
            with self.subTest(value=value):
                config = original.replace("interval = 10\n", "")
                if value is not None:
                    config += "interval = " + value + "\n"
                (self.sysfs / "watchdog.conf").write_text(config)
                result = self.enable()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("must be a positive integer", result.stderr)
                self.assertFalse(self.log.exists())
                self.assertEqual(self.pair(), (600, 300))

    def test_missing_daemon_config_rejects_validation(self):
        (self.sysfs / "watchdog.conf").unlink()
        result = self.run_script({}, "main --validate '{}'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cannot read watchdog keepalive interval", result.stderr)
        self.assertFalse(self.log.exists())

    def test_interval_with_leading_zero_is_decimal(self):
        config = (self.sysfs / "watchdog.conf").read_text().replace("interval = 10", "interval = 010")
        (self.sysfs / "watchdog.conf").write_text(config)
        result = self.run_script({"timeout": "20", "pretimeout": "0"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())

    def test_unsafe_driver_rounding_triggers_cleanup_before_start(self):
        (self.sysfs / "round-timeout-once").touch()
        result = self.enable({"timeout": "320", "pretimeout": "300"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("at least twice the keepalive interval", result.stderr)
        self.assertNotIn("systemctl start", self.log.read_text())
        self.assert_inactive()
        self.assertEqual(self.pair(), (319, 300))

    def test_unsafe_readback_after_start_triggers_cleanup(self):
        (self.sysfs / "post-start-timeout").write_text("319\n")
        result = self.enable({"timeout": "320", "pretimeout": "300"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("at least twice the keepalive interval", result.stderr)
        self.assertIn("systemctl start", self.log.read_text())
        self.assert_inactive()
        self.assertEqual((self.sysfs / "service-enabled").read_text().strip(), "disabled")

    def test_safe_readback_after_start_is_accepted(self):
        (self.sysfs / "post-start-timeout").write_text("320\n")
        result = self.enable({"timeout": "321", "pretimeout": "300"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pair(), (320, 300))
        self.assertEqual((self.sysfs / "service-state").read_text().strip(), "active")

    def test_disable_checks_nowayout_before_stopping_keepalives(self):
        self.make_active()
        (self.sysfs / "nowayout").write_text("1\n")
        result = self.run_script({}, "disable_watchdog")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.exists())
        self.assertEqual((self.sysfs / "service-state").read_text().strip(), "active")

    def test_disable_reports_stop_failure_without_disabling_autostart(self):
        self.make_active()
        (self.sysfs / "fail-stop").touch()
        result = self.run_script({}, "disable_watchdog")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("service=active", result.stderr)
        self.assertNotIn("systemctl disable", self.log.read_text())

    def test_disable_reports_device_that_cannot_be_disarmed(self):
        self.make_active()
        (self.sysfs / "failed-disarm-once").touch()
        (self.sysfs / "fail-disarm").touch()
        result = self.run_script({}, "disable_watchdog")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("state=active", result.stderr)
        self.assertNotIn("systemctl disable", self.log.read_text())

    def test_disable_disarms_and_disables_autostart(self):
        self.make_active()
        result = self.run_script({}, "disable_watchdog")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_inactive()
        self.assertEqual((self.sysfs / "service-enabled").read_text().strip(), "disabled")

    def test_disable_autostart_failure_reports_actual_inactive_state(self):
        self.make_active()
        (self.sysfs / "fail-disable-once").touch()
        result = self.run_script({}, "disable_watchdog")
        self.assertNotEqual(result.returncode, 0)
        self.assert_inactive()
        self.assertIn("disabling automatic startup failed", result.stderr)

    def test_boot_starts_asynchronously(self):
        result = self.run_script({"enabled": "true"}, "main")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("systemctl start --no-block", self.log.read_text())

    def test_cli_apply_waits_for_started_daemon(self):
        result = self.run_script({"enabled": "true"}, "main --apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.sysfs / "service-state").read_text().strip(), "active")
        self.assertNotIn("--no-block", self.log.read_text())


    def test_usage_describes_each_mode_without_changing_runtime(self):
        result = self.run_script({}, "main --help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--apply", result.stdout)
        self.assertIn("--validate <json>", result.stdout)
        self.assertIn("inactive watchdog", result.stdout)
        self.assertFalse(self.log.exists())

    def test_bad_command_arguments_do_not_fall_through_to_apply(self):
        for action in ("main --apply extra", "main --validate", "main --validate '{}' extra",
                       "main --unknown", "main --help extra", "main ''", "main --validate-inactive '{}'"):
            with self.subTest(action=action):
                result = self.run_script({"enabled": "true"}, action)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.log.exists())
                self.assert_inactive()

    def test_validation_rejects_invalid_json_and_nonobjects(self):
        for value in ("not-json", "[]", "null", '"text"'):
            with self.subTest(value=value):
                result = self.run_script({}, "main --validate '" + value + "'")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("must be a JSON object", result.stderr)
                self.assertFalse(self.log.exists())

    def test_validation_candidate_does_not_replace_config_outside_handler(self):
        action = '''validate_watchdog_config '{"timeout":"480","pretimeout":"180"}' && get_watchdog_timeout'''
        result = self.run_script({}, action)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "600")
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
