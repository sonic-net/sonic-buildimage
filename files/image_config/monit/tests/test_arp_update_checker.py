import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import call, patch


CHECKER = Path(__file__).resolve().parents[1] / "arp_update_checker"
RESTART = ["docker", "exec", "swss", "supervisorctl", "restart", "arp_update"]


class TestArpUpdateChecker(unittest.TestCase):
    def check_tree(self, processes, expect_restart):
        """Each row is (PID, parent PID, elapsed seconds, name); arp_update is PID 100."""
        def fake_output(cmd):
            if cmd in (["ps", "-C", "arp_update", "-o", "pid="],
                       ["pgrep", "-f", "arp_update"], ["pgrep", "-x", "arp_update"]):
                return b"100\n"
            if cmd[:4] == ["ps", "-o", "pid=,etimes=", "--ppid"] or cmd[:2] == ["pgrep", "-P"]:
                parent = int(cmd[-1])
                rows = []
                for pid, ppid, age, _ in processes:
                    if ppid == parent:
                        rows.append(f"{pid}\n" if cmd[0] == "pgrep" else f"{pid} {age}\n")
                if not rows:
                    raise subprocess.CalledProcessError(1, cmd)  # no matching children
                return "".join(rows).encode()
            if cmd[:2] == ["ps", "-p"] and cmd[3:] == ["-o", "comm=,etimes="]:
                for pid, _, age, name in processes:
                    if pid == int(cmd[2]):
                        return f"{name} {age}\n".encode()
                raise subprocess.CalledProcessError(1, cmd)  # no such PID
            if cmd[0] == "top":
                rows = [f"{pid} root {name}\n" for pid, _, _, name in processes]
                return ("PID USER COMMAND\n100 root arp_update\n" + "".join(rows)).encode()
            self.fail(f"Unexpected command: {cmd}")

        with patch("subprocess.check_output", side_effect=fake_output), \
             patch("subprocess.check_call") as docker, patch("syslog.syslog"):
            exit_code = 0
            try:
                runpy.run_path(str(CHECKER), run_name="__main__")
            except SystemExit as result:
                exit_code = result.code
            if expect_restart:
                self.assertEqual(docker.call_args_list.count(call(RESTART)), 1,
                                 "Expected exactly one arp_update restart")
                self.assertEqual(exit_code, 1)
            else:
                docker.assert_not_called()
                self.assertEqual(exit_code, 0)

    def test_slow_ping_under_overdue_timeout_requests_restart(self):
        for probe in ("ping", "ping6"):
            with self.subTest(probe=probe):
                self.check_tree([(200, 100, 9, "timeout"), (300, 200, 8, probe)],
                                expect_restart=True)

    def test_slow_direct_probe_requests_restart(self):
        for probe in ("arping", "ndisc6"):
            with self.subTest(probe=probe):
                self.check_tree([(200, 100, 8, probe)], expect_restart=True)

    def test_normally_completing_wrapped_ping_does_not_restart(self):
        self.check_tree([(200, 100, 1, "timeout"), (300, 200, 1, "ping")],
                        expect_restart=False)

    def test_overdue_timeout_with_probe_at_five_seconds_does_not_restart(self):
        self.check_tree([(200, 100, 9, "timeout"), (300, 200, 5, "ping6")],
                        expect_restart=False)

    def test_sleep_120_does_not_restart(self):
        # Sixty seconds into the worker's normal "sleep 120".
        self.check_tree([(200, 100, 60, "sleep")], expect_restart=False)

    def test_unrelated_slow_ping_is_not_the_wrappers_child(self):
        self.check_tree([(200, 100, 9, "timeout"), (300, 999, 8, "ping6")],
                        expect_restart=False)


if __name__ == "__main__":
    unittest.main()
