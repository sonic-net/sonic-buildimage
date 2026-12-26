#!/usr/bin/env python3
"""Check HFT's installed CLI contract, not Redis/netlink/OTEL service operation.

The VS validator separately binds installed files and native ELF bytes to the
selected source-owner TARs. Only clap's early-exit paths are invoked here; this
probe never starts supervisord, counters collection, or a telemetry exporter.
"""

import configparser
import json
from pathlib import Path
import re
import subprocess


SCRIPTS = ("docker_init.sh", "countersyncd.sh", "start.sh", "readiness_probe_hook")
INVALID_OPTION = "--hft-probe-invalid-option"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_configuration(root):
    for name in (*SCRIPTS, "countersyncd"):
        path = root / "usr/bin" / name
        require(path.is_file() and path.stat().st_mode & 0o111, "Missing executable HFT file: " + name)
    critical = (root / "etc/supervisor/critical_processes").read_text().splitlines()
    require("program:countersyncd" in critical, "countersyncd is not a critical process")
    config = configparser.ConfigParser(interpolation=None)
    config.read(root / "etc/supervisor/conf.d/supervisord.conf")
    service = config["program:countersyncd"]
    require(service["command"] == "/usr/bin/countersyncd.sh %(ENV_HFT_CONTAINER_ARGS)s",
            "Supervisor does not use the installed countersyncd launcher")
    require(service.getboolean("autorestart") and service["exitcodes"] == "0,125" and
            service["dependent_startup_wait_for"] == "start:exited", "HFT supervisor restart/startup contract differs")


def command(executable, option):
    # Do not inherit host-mounted settings or HFT/COUNTERSYNCD option overrides.
    return subprocess.run(
        ["/usr/bin/" + executable, option],
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HFT_CONFIG_FILE": "/dev/null"},
        capture_output=True, text=True, check=False, timeout=15,
    )


def verify_cli():
    help_result = command("countersyncd", "--help")
    require(help_result.returncode == 0 and "Usage:" in help_result.stdout and
            "countersyncd" in help_result.stdout and "--help" in help_result.stdout and
            "--version" in help_result.stdout, "Installed countersyncd help failed")
    version = command("countersyncd", "--version")
    require(version.returncode == 0 and re.fullmatch(r"countersyncd \S+\n?", version.stdout),
            "Installed countersyncd version failed")
    for launcher in ("docker_init.sh", "countersyncd.sh"):
        for option, expected in (("--help", help_result.stdout), ("--version", version.stdout)):
            result = command(launcher, option)
            # countersyncd.sh also emits its own launch diagnostic on stdout.
            require(result.returncode == 0 and result.stdout.endswith(expected),
                    launcher + " did not forward " + option + " to countersyncd")
    for executable in ("countersyncd", "countersyncd.sh"):
        result = command(executable, INVALID_OPTION)
        require(result.returncode == 2 and "unexpected argument" in result.stderr and
                INVALID_OPTION in result.stderr, executable + " did not reject the invalid CLI option")
    return {"status": "passed", "scope": "installed-cli", "version": version.stdout.strip(),
            "help_forwarding": True, "invalid_option_rejected": True,
            "service_operation_tested": False}


def main():
    verify_configuration(Path("/"))
    print(json.dumps(verify_cli(), sort_keys=True))


if __name__ == "__main__":
    main()
