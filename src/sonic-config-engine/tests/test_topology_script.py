import os
from pathlib import Path
import subprocess
import textwrap

import pytest


@pytest.mark.parametrize("action", ["start", "stop"])
def test_topology_uses_unix_platform_lookup_before_minigraph_fallback(tmp_path, action):
    source = Path(__file__).resolve().parents[3] / "files/image_config/topology/topology.sh"
    script = tmp_path / "topology.sh"
    script.write_text(source.read_text().replace("/etc/sonic/", "./etc/sonic/")
                      .replace("/usr/share/sonic/device/", "./device/"))

    sonic_dir = tmp_path / "etc/sonic"
    sonic_dir.mkdir(parents=True)
    (sonic_dir / "minigraph.xml").touch()

    # Simulate a missing local platform and accept only the explicit Unix read.
    common = tmp_path / "sonic_py_common"
    common.mkdir()
    (common / "__init__.py").touch()
    (common / "device_info.py").write_text(textwrap.dedent('''\
        def get_platform(*, config_db):
            assert config_db is None
            return None

        def get_localhost_info(field, *, use_tcp):
            assert field == "platform"
            assert use_tcp is False
            return "test-platform"
        '''))

    # CONFIG_DB has no HWSKU. The minigraph command needs the recovered platform.
    cfggen = tmp_path / "sonic-cfggen"
    cfggen.write_text(textwrap.dedent('''\
        #!/bin/bash
        case "$1" in
            -d) [[ "$2" == --redis-unix-socket ]] ;;
            -m)
                [[ "$PLATFORM" == test-platform ]] || exit 1
                printf 'msft_test\\n'
                ;;
            *) exit 1 ;;
        esac
        '''))
    cfggen.chmod(0o755)

    hook = tmp_path / "device/test-platform/msft_test/topology.sh"
    hook.parent.mkdir(parents=True)
    hook.write_text('#!/bin/bash\nprintf "platform hook %s\\n" "$1"\n')
    hook.chmod(0o755)

    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ.get("PATH", os.defpath),
               PYTHONPATH=str(tmp_path))
    env.pop("PLATFORM", None)
    env.pop("BASH_ENV", None)
    result = subprocess.run(["bash", str(script), action], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=20)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == f"platform hook {action}\n"
