import importlib.util
import json
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
MUX_DEFAULT = (
    "{% if 'subtype' in DEVICE_METADATA['localhost'] and DEVICE_METADATA['localhost']['subtype'] "
    "== 'DualToR' %}enabled{% else %}always_disabled{% endif %}"
)


@pytest.fixture
def preflight(monkeypatch):
    monkeypatch.delenv("SONIC_FEATURE_PREFLIGHT_SKIP_LIVE", raising=False)
    monkeypatch.syspath_prepend(str(ROOT / "src/sonic-py-common/sonic_py_common"))
    spec = importlib.util.spec_from_file_location("feature_preflight", str(ROOT / "installer/feature_preflight.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def save_config(directory, filename, feature_table):
    (directory / filename).write_text(json.dumps({"FEATURE": feature_table}), encoding="utf-8")


def completed(command, output):
    return subprocess.CompletedProcess(command, 0, stdout=output.encode("utf-8"), stderr=b"")


def set_namespaces(monkeypatch, preflight, tmp_path, names):
    netns = tmp_path / "netns"
    netns.mkdir()
    for name in names:
        (netns / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(preflight, "NETNS_DIR", str(netns))


def set_live_config(monkeypatch, preflight, host, asic):
    results = {
        ("sonic-cfggen", "-d", "--var-json", "FEATURE"): host,
        ("sonic-cfggen", "-n", "asic0", "-d", "--var-json", "FEATURE"): asic,
    }

    def run(command, **kwargs):
        return completed(command, json.dumps(results[tuple(command)]))

    monkeypatch.setattr(preflight, "list_namespaces", lambda: ["asic0"])
    monkeypatch.setattr(preflight.subprocess, "run", run)


def test_passes_literals_and_shipped_defaults_on_saved_and_live_config(preflight, tmp_path, monkeypatch):
    save_config(tmp_path, "config_db.json", {"mux": {"state": MUX_DEFAULT}})
    save_config(tmp_path, "config_db0.json", {"lldp": {"has_global_scope": False}})
    save_config(tmp_path, "config_db_backup.json", {"bgp": {"state": "not-migrated"}})
    set_live_config(monkeypatch, preflight, {"database": {"state": "always_enabled"}},
                    {"teamd": {"state": "disabled", "delayed": "false"}})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 0


def test_rejects_unsupported_values_and_identifies_sources(preflight, tmp_path, monkeypatch, capsys):
    save_config(tmp_path, "config_db0.json", {"lldp": {"has_per_asic_scope": "bad-saved-value"}})
    set_live_config(monkeypatch, preflight, {"bgp": {"state": "bad-host-value"}},
                    {"teamd": {"delayed": "bad-asic-value"}})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "config_db0.json: FEATURE|lldp field has_per_asic_scope" in error
    assert "live CONFIG_DB (host): FEATURE|bgp field state" in error
    assert "live CONFIG_DB (asic0): FEATURE|teamd field delayed" in error
    assert "bad-" not in error


def test_blocks_when_live_feature_table_is_not_ready(preflight, tmp_path, monkeypatch, capsys):
    set_live_config(monkeypatch, preflight, {}, {})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    assert "live CONFIG_DB (host): FEATURE is not ready" in capsys.readouterr().err


@pytest.mark.parametrize(("contents", "message"), [
    ("not JSON", "Cannot read"),
    ("[]", "expected a configuration object"),
])
def test_blocks_when_a_saved_config_cannot_be_read(preflight, tmp_path, capsys, contents, message):
    (tmp_path / "config_db.json").write_text(contents, encoding="utf-8")
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "config_db.json" in error
    assert message in error


def test_reports_malformed_tables_rows_and_non_string_states(preflight, tmp_path, monkeypatch, capsys):
    save_config(tmp_path, "config_db.json", ["not a FEATURE table"])
    set_live_config(monkeypatch, preflight, {"database": {"state": True}}, {"teamd": []})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "config_db.json: FEATURE is not an object" in error
    assert "live CONFIG_DB (host): FEATURE|database field state" in error
    assert "live CONFIG_DB (asic0): FEATURE|teamd is not an object" in error


def test_checks_only_valid_asic_namespaces_from_netns_dir(preflight, tmp_path, monkeypatch):
    set_namespaces(monkeypatch, preflight, tmp_path,
                   ["asic1", "asic0", "unrelated", "asic0;reboot", "asic-2", "ASIC3", "asic4 x", "asic5.bak"])
    commands = []

    def run(command, **kwargs):
        assert "shell" not in kwargs and kwargs["timeout"] == 30
        commands.append(command)
        return completed(command, '{"database":{"state":"always_enabled"}}')

    monkeypatch.setattr(preflight.subprocess, "run", run)
    assert preflight.main(["--config-dir", str(tmp_path)]) == 0
    assert [command[:3] for command in commands] == [
        ["sonic-cfggen", "-d", "--var-json"],
        ["sonic-cfggen", "-n", "asic0"],
        ["sonic-cfggen", "-n", "asic1"],
    ]


def test_missing_netns_dir_means_no_asic_namespaces(preflight, tmp_path, monkeypatch):
    monkeypatch.setattr(preflight, "NETNS_DIR", str(tmp_path / "missing"))
    assert preflight.list_namespaces() == []


def test_blocks_with_hint_when_netns_dir_cannot_be_read(preflight, tmp_path, monkeypatch, capsys):
    (tmp_path / "netns").write_text("", encoding="utf-8")
    monkeypatch.setattr(preflight, "NETNS_DIR", str(tmp_path / "netns"))
    monkeypatch.setattr(preflight.subprocess, "run",
                        lambda command, **kwargs: completed(command, '{"database":{"state":"always_enabled"}}'))
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "Cannot read ASIC namespaces" in error
    assert "SONIC_FEATURE_PREFLIGHT_SKIP_LIVE=1" in error


def test_unexpected_live_check_error_blocks_with_hint_instead_of_traceback(preflight, tmp_path, monkeypatch,
                                                                           capsys):
    def run(command, **kwargs):
        raise TypeError("unexpected secret-detail")

    monkeypatch.setattr(preflight, "list_namespaces", lambda: [])
    monkeypatch.setattr(preflight.subprocess, "run", run)
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "Internal error while checking live CONFIG_DB (TypeError)" in error
    assert "SONIC_FEATURE_PREFLIGHT_SKIP_LIVE=1" in error
    assert "Traceback" not in error
    assert "secret-detail" not in error


def test_unexpected_saved_config_error_blocks_without_live_hint(preflight, tmp_path, monkeypatch, capsys):
    def unsupported_fields(source, table):
        raise RuntimeError("unexpected")

    save_config(tmp_path, "config_db.json", {"bgp": {"state": "enabled"}})
    monkeypatch.setattr(preflight, "unsupported_fields", unsupported_fields)
    monkeypatch.setenv("SONIC_FEATURE_PREFLIGHT_SKIP_LIVE", "1")
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "Internal error while checking saved configuration files (RuntimeError)" in error
    assert "set SONIC_FEATURE_PREFLIGHT_SKIP_LIVE=1" not in error


def test_blocks_when_feature_rules_cannot_be_loaded(preflight, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(preflight, "FEATURE_RULES_ERROR", SyntaxError("invalid syntax"))
    monkeypatch.setenv("SONIC_FEATURE_PREFLIGHT_SKIP_LIVE", "1")
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    assert "Cannot load the FEATURE rules shipped with the new image (SyntaxError)" in capsys.readouterr().err


def test_aboot_runs_preflight_only_before_installing_a_new_image():
    script = (ROOT / "files/Aboot/boot0.j2").read_text(encoding="utf-8")
    start = script.index('    is_swi_installed "$swipath"')
    install_block = script[start:script.index('info "Using previously installed image"', start)]
    call = install_block.index("run_feature_preflight || exit 1")
    assert install_block.index('if [ "$swi_installed" -ne $SWI_ALREADY_INSTALLED ]') < call
    for change in ("rm -rf $image_path", "clean_flash", "secureboot_install", "regular_install"):
        assert call < install_block.index(change)
    assert script.count("run_feature_preflight") == 2


def test_blocks_when_an_asic_db_read_times_out(preflight, tmp_path, monkeypatch, capsys):
    def run(command, **kwargs):
        if "-n" in command:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"], output=b"partial-output")
        return completed(command, '{"database":{"state":"always_enabled"}}')

    monkeypatch.setattr(preflight, "list_namespaces", lambda: ["asic0"])
    monkeypatch.setattr(preflight.subprocess, "run", run)
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "Cannot read live CONFIG_DB (asic0)" in error
    assert "partial-output" not in error
    assert "SONIC_FEATURE_PREFLIGHT_SKIP_LIVE=1" in error


def write_golden(directory, config):
    (directory / "golden_config_db.json").write_text(json.dumps(config), encoding="utf-8")


@pytest.mark.parametrize(("golden", "source"), [
    ({"FEATURE": {"bgp": {"state": "bad-golden-value"}}}, "golden_config_db.json: FEATURE|bgp field state"),
    ({"localhost": {"FEATURE": {"bgp": {"state": "enabled"}}},
      "asic0": {"FEATURE": {"teamd": {"delayed": "bad-golden-value"}}}},
     "golden_config_db.json (asic0): FEATURE|teamd field delayed"),
])
def test_rejects_unsupported_golden_config_values(preflight, tmp_path, monkeypatch, capsys, golden, source):
    write_golden(tmp_path, golden)
    set_live_config(monkeypatch, preflight, {"database": {"state": "always_enabled"}}, {})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert source in error
    assert "bad-golden-value" not in error
    assert "SONIC_FEATURE_PREFLIGHT_SKIP_LIVE" not in error


def test_accepts_supported_golden_config_in_both_layouts(preflight, tmp_path, monkeypatch):
    set_live_config(monkeypatch, preflight, {"database": {"state": "always_enabled"}}, {})
    for golden in ({"FEATURE": {"mux": {"state": MUX_DEFAULT}}, "DEVICE_METADATA": {}},
                   {"localhost": {"FEATURE": {"lldp": {"has_global_scope": True}}}, "asic0": {"PORT": {}}}):
        write_golden(tmp_path, golden)
        assert preflight.main(["--config-dir", str(tmp_path)]) == 0


def test_rejects_malformed_golden_config_scope(preflight, tmp_path, capsys):
    write_golden(tmp_path, {"asic0": ["not an object"]})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    assert "golden_config_db.json (asic0): expected a configuration object" in capsys.readouterr().err


def test_skip_live_checks_only_saved_configuration(preflight, tmp_path, monkeypatch, capsys):
    def run(command, **kwargs):
        raise AssertionError("live configuration must not be read")

    monkeypatch.setattr(preflight.subprocess, "run", run)
    monkeypatch.setenv("SONIC_FEATURE_PREFLIGHT_SKIP_LIVE", "1")
    save_config(tmp_path, "config_db.json", {"bgp": {"state": "enabled"}})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 0
    assert "live CONFIG_DB FEATURE tables are not checked" in capsys.readouterr().err

    save_config(tmp_path, "config_db0.json", {"bgp": {"state": "bad-saved-value"}})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    assert "config_db0.json: FEATURE|bgp field state" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["", "0", "true", "yes"])
def test_only_exact_skip_value_disables_live_checks(preflight, tmp_path, monkeypatch, capsys, value):
    monkeypatch.setenv("SONIC_FEATURE_PREFLIGHT_SKIP_LIVE", value)
    set_live_config(monkeypatch, preflight, {}, {})
    assert preflight.main(["--config-dir", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert "live CONFIG_DB (host): FEATURE is not ready" in error
    assert "are not checked" not in error
