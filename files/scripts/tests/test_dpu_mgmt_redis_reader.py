"""Check the DPU metadata reader's SONiC CLI arguments and failure paths."""

import json
import os
from pathlib import Path
import subprocess

import pytest


SOURCE = Path(__file__).resolve().parents[1] / "sonic-dpu-mgmt-traffic.sh"


@pytest.fixture
def run_validation(tmp_path):
    cli = tmp_path / "sonic-db-cli"
    cli.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "with Path('calls.jsonl').open('a') as calls:\n"
        "    print(json.dumps(sys.argv[1:]), file=calls)\n"
        "for args, output, status in json.loads(Path('replies.json').read_text()):\n"
        "    if sys.argv[1:] == args:\n"
        "        print(output)\n"
        "        sys.exit(status)\n"
        "sys.exit(2)\n"
    )
    cli.chmod(0o755)
    source = SOURCE.read_text()
    start = source.index("inbound_validation(){")
    end = source.index("\n}\n", start) + 3
    shell = source[start:end] + """
dpu_l=()
declare -A midplane_dict midplane_ip_dict
midplane_iface=bridge-midplane
arg_dpu_names=all
arg_port_list=1234
normalize_port() { printf '%s\\n' "$1"; }
port_use_validation() { return 0; }
inbound_validation
printf '%s %s\\n' "${midplane_dict[dpu0]}" "${midplane_ip_dict[dpu0]}"
"""

    def run(replies):
        (tmp_path / "replies.json").write_text(json.dumps(replies))
        env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"])
        result = subprocess.run(["bash", "-c", shell], env=env, cwd=tmp_path,
                                capture_output=True, text=True, timeout=10)
        calls = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]
        return result, calls

    return run


def test_dpu_metadata_reads_use_the_local_database(run_validation):
    commands = [
        ["-s", "CONFIG_DB", "KEYS", "DPUS*"],
        ["-s", "CONFIG_DB", "HGET", "DPUS|dpu0", "midplane_interface"],
        ["-s", "CONFIG_DB", "HGET", "DHCP_SERVER_IPV4_PORT|bridge-midplane|Ethernet0", "ips@"],
    ]
    result, calls = run_validation([
        (commands[0], "DPUS|dpu0", 0),
        (commands[1], "Ethernet0", 0),
        (commands[2], "169.254.1.1", 0),
    ])
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "Ethernet0 169.254.1.1"
    assert calls == commands


@pytest.mark.parametrize(("status", "message"), [
    (0, "No dpus detected"),
    (1, "Cannot read DPU metadata"),
])
def test_missing_dpu_keys_stop_validation(run_validation, status, message):
    command = ["-s", "CONFIG_DB", "KEYS", "DPUS*"]
    result, calls = run_validation([(command, "", status)])
    assert result.returncode == 1
    assert message in result.stdout + result.stderr
    assert calls == [command]
