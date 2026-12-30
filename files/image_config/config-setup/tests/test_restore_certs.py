"""Exercise certificate migration with a temporary /etc/sonic tree."""

import json
import stat
import subprocess
from pathlib import Path

import pytest


def restore(root):
    key = root / "cert/server.key"
    config = {"GNMI": {"certs": {"server_key": str(key)}}}
    (root / "old_config/config_db.json").write_text(json.dumps(config))

    # Load the real functions without running platform detection or boot.
    script = (Path(__file__).resolve().parents[1] / "config-setup").read_text()
    functions = script[:script.index("# read SONiC immutable variables")]
    functions = functions.replace("/etc/sonic", str(root))
    return subprocess.run(
        ["bash", "-e"], input=functions + "\ncopy_configured_cert_files\n",
        text=True, check=True, stdout=subprocess.PIPE, timeout=5,
    ).stdout


@pytest.mark.parametrize("existing", [False, True])
def test_restore_only_missing_key(tmp_path, existing):
    saved = tmp_path / "old_config/cert/server.key"
    saved.parent.mkdir(parents=True)
    saved.write_text("saved")
    saved.chmod(0o600)
    key = tmp_path / "cert/server.key"
    key.parent.mkdir()
    if existing:
        key.write_text("existing")
        key.chmod(0o640)

    restore(tmp_path)
    assert key.read_text() == ("existing" if existing else "saved")
    assert stat.S_IMODE(key.stat().st_mode) == (0o640 if existing else 0o600)


def test_restore_directory_link_and_target(tmp_path):
    backup = tmp_path / "old_config"
    (backup / "keys").mkdir(parents=True)
    (backup / "keys/server.key").write_text("saved")
    (backup / "cert").symlink_to("keys")

    restore(tmp_path)
    assert (tmp_path / "cert").is_symlink()
    assert (tmp_path / "cert/server.key").read_text() == "saved"


def test_skip_backup_link_when_destination_is_directory(tmp_path):
    backup = tmp_path / "old_config"
    backup.mkdir()
    (tmp_path / "cert").mkdir()
    (tmp_path / "keys").mkdir()
    (tmp_path / "keys/server.key").write_text("live")
    (backup / "cert").symlink_to(tmp_path / "keys")

    log = restore(tmp_path)
    assert not (tmp_path / "cert/server.key").exists()
    assert "Skipping SONiC certificate cert/server.key" in log
