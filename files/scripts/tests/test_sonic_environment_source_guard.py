"""Ensure root startup scripts validate persisted sonic-environment before sourcing it."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_FUNCTIONS = {
    ROOT / "files/build_templates/docker_image_ctl.j2": "sourceSonicEnvironment",
    ROOT / "files/image_config/topology/topology.sh": "source_sonic_environment",
    ROOT / "dockers/docker-restapi-sidecar/systemd_scripts/v1/restapi.sh_202311":
        "sourceSonicEnvironment",
    ROOT / "dockers/docker-restapi-sidecar/systemd_scripts/v1/restapi.sh_202405":
        "sourceSonicEnvironment",
    ROOT / "dockers/docker-restapi-sidecar/systemd_scripts/v1/restapi.sh_202411":
        "sourceSonicEnvironment",
    ROOT / "dockers/docker-restapi-sidecar/systemd_scripts/v1/restapi.sh_202505":
        "sourceSonicEnvironment",
    ROOT / "dockers/docker-restapi-sidecar/systemd_scripts/v1/restapi.sh_202511":
        "sourceSonicEnvironment",
}


def extract_function(script_text, function_name):
    """Extract the small plain-shell preflight function, leaving Jinja out of execution."""
    lines = script_text.splitlines()
    starts = (
        f"function {function_name}()",
        f"{function_name}() {{",
    )
    start = next((i for i, line in enumerate(lines) if line.strip() in starts), None)
    if start is None:
        raise AssertionError(f"{function_name} was not found")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() == "}"), None)
    if end is None:
        raise AssertionError(f"end of {function_name} was not found")
    return "\n".join(lines[start:end + 1])


class SonicEnvironmentSourceGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sonic-env-guard-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.fake_python = self.bin / "python3"
        self.fake_python.write_text("#!/bin/sh\nexit \"${SONIC_ENV_VALIDATOR_STATUS:-1}\"\n")
        self.fake_python.chmod(0o755)

    def run_source_function(self, function, function_name, env_file, validator_status):
        command = (
            function
            + f'\n{function_name} "$1"\n'
            + 'status=$?\nprintf "%s\\n%s" "$status" "${PLATFORM-}"\n'
        )
        env = dict(os.environ)
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["SONIC_ENV_VALIDATOR_STATUS"] = str(validator_status)
        return subprocess.run(
            ["bash", "-c", command, "test", str(env_file)],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
            timeout=10,
        )

    def test_all_source_call_sites_validate_before_loading(self):
        for path, function_name in SCRIPT_FUNCTIONS.items():
            with self.subTest(script=path.name):
                source = path.read_text()
                call = f"{function_name} /etc/sonic/sonic-environment"
                self.assertIn(call, source)
                self.assertIn("is_sonic_environment_safe", source)
                self.assertLess(source.index(call), source.index("case \"$1\" in"))
                self.assertNotIn(
                    "[ -f /etc/sonic/sonic-environment ] && . /etc/sonic/sonic-environment",
                    source,
                )

    def test_unsafe_environment_is_ignored_before_shell_execution(self):
        sentinel = self.root / "executed"
        env_file = self.root / "sonic-environment"
        env_file.write_text(f"PLATFORM=valid; touch {sentinel}\n")

        for path, function_name in SCRIPT_FUNCTIONS.items():
            with self.subTest(script=path.name):
                function = extract_function(path.read_text(), function_name)
                result = self.run_source_function(
                    function, function_name, env_file, validator_status=1
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "0\n")
                self.assertFalse(sentinel.exists())

    def test_validated_environment_is_loaded(self):
        env_file = self.root / "sonic-environment"
        env_file.write_text("PLATFORM=x86_64-kvm_x86_64-r0\n")

        for path, function_name in SCRIPT_FUNCTIONS.items():
            with self.subTest(script=path.name):
                function = extract_function(path.read_text(), function_name)
                result = self.run_source_function(
                    function, function_name, env_file, validator_status=0
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), ["0", "x86_64-kvm_x86_64-r0"])

    def test_missing_environment_file_remains_optional(self):
        env_file = self.root / "missing-sonic-environment"

        for path, function_name in SCRIPT_FUNCTIONS.items():
            with self.subTest(script=path.name):
                function = extract_function(path.read_text(), function_name)
                result = self.run_source_function(
                    function, function_name, env_file, validator_status=1
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "0\n")


if __name__ == "__main__":
    unittest.main()
