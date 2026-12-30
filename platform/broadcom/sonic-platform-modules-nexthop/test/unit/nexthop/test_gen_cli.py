#!/usr/bin/env python

# Copyright 2025 Nexthop Systems Inc. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import click
import json
import textwrap
import tempfile
import os
import pytest

from click.testing import CliRunner


@pytest.fixture(scope="function", autouse=True)
def gen_cli_module():
    """Loads the module before each test. This is to let conftest.py inject deps first."""
    from nexthop import gen_cli

    yield gen_cli


def test_generate_pddf_device_json_success(gen_cli_module):
    INPUT_PDDF_DEVICE_TEMPLATE = textwrap.dedent(
        """
        {
          "COMPONENT1": {
            "attr_list":
            [
              { "attr_name": "version", "get_cmd": "fpga read32 {{switchcard_fpga_bdf}} 0x0 | sed 's/^0x//'" }
            ]
          },
          "MULTIFPGAPCIE0": {
            "dev_info": {
              "device_name": "CPU_FPGA",
              "device_bdf": "{{cpu_card_fpga_bdf}}",
              "dev_attr": {}
            }
          },
          "MULTIFPGAPCIE1": {
            "dev_info": {
              "device_bdf": "{{switchcard_fpga_bdf}}"
            }
          }
        }
        """
    )
    INPUT_PCIE_VARIABLES = textwrap.dedent(
        """
        - name: "cpu_card_fpga_bdf"
          lookup_command: "echo 03 | xargs printf '0000:%s:00.0'"

        - name: "switchcard_fpga_bdf"
          lookup_command: "echo 04 | xargs printf '0000:%s:00.0'"
        """
    )
    INPUT_PLATFORM_JSON = textwrap.dedent(
        """
        {
          "chassis": {
            "name": "NH-4010-F"
            }
        }
        """
    )
    EXPECTED_PDDF_DEVICE_JSON = textwrap.dedent(
        """
        {
          "COMPONENT1": {
            "attr_list":
            [
              { "attr_name": "version", "get_cmd": "fpga read32 0000:04:00.0 0x0 | sed 's/^0x//'" }
            ]
          },
          "MULTIFPGAPCIE0": {
            "dev_info": {
              "device_name": "CPU_FPGA",
              "device_bdf": "0000:03:00.0",
              "dev_attr": {}
            }
          },
          "MULTIFPGAPCIE1": {
            "dev_info": {
              "device_bdf": "0000:04:00.0"
            }
          }
        }
        """
    )

    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        vars_path = os.path.join(temp_dir, "pcie-variables.yaml")
        template_path = os.path.join(temp_dir, "pddf-device.json.j2")
        platform_json_path = os.path.join(temp_dir, "platform.json")
        output_path = os.path.join(temp_dir, "pddf-device.json")

        # Given
        with open(vars_path, "w") as f:
            f.write(INPUT_PCIE_VARIABLES)
        with open(template_path, "w") as f:
            f.write(INPUT_PDDF_DEVICE_TEMPLATE)
        with open(platform_json_path, "w") as f:
            f.write(INPUT_PLATFORM_JSON)

        # When
        result = runner.invoke(
            gen_cli_module.pddf_device_json_base,
            [
                f"--template_filepath={template_path}",
                f"--vars_filepath={vars_path}",
                f"--platform_json_filepath={platform_json_path}",
                f"--output_filepath={output_path}",
            ],
        )

        # Then
        assert result.exit_code == 0
        assert os.path.exists(output_path)
        with open(output_path, "r") as f:
            generated_content = f.read()
        assert generated_content == EXPECTED_PDDF_DEVICE_JSON


def test_generate_pddf_device_json_resolves_feature_flag(gen_cli_module, monkeypatch):
    """End-to-end through the command: a `{% if flag %}` in pddf-device.json.j2 is
    resolved from feature-flags.json by reading the FPGA revision register. The
    register read is mocked, so the rendered branch tracks the flag's truth."""
    from nexthop import fpga_lib

    INPUT_PDDF_DEVICE_TEMPLATE = textwrap.dedent(
        """
        {
          "FAN": {
            "attr_offset": "{% if fan_duty_packed_in_one_word %}0xc4{% else %}0x250{% endif %}"
          }
        }
        """
    )
    INPUT_PCIE_VARIABLES = textwrap.dedent(
        """
        - name: "switchcard_fpga_1_bdf"
          lookup_command: "echo 05 | xargs printf '0000:%s:00.0'"
        """
    )
    INPUT_FEATURE_FLAGS = textwrap.dedent(
        """
        [
          {
            "name": "fan_duty_packed_in_one_word",
            "source": "fpga_version",
            "bdf_var": "switchcard_fpga_1_bdf",
            "reg_offset": "0x0",
            "mask": "0xfff",
            "comparison": "LESS_THAN_OR_EQUAL",
            "version": "0x304"
          }
        ]
        """
    )
    INPUT_PLATFORM_JSON = textwrap.dedent(
        """
        {
          "chassis": {
            "name": "NH-4210-F"
            }
        }
        """
    )

    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        vars_path = os.path.join(temp_dir, "pcie-variables.yaml")
        template_path = os.path.join(temp_dir, "pddf-device.json.j2")
        platform_json_path = os.path.join(temp_dir, "platform.json")
        feature_flags_path = os.path.join(temp_dir, "feature-flags.json")
        output_path = os.path.join(temp_dir, "pddf-device.json")

        with open(vars_path, "w") as f:
            f.write(INPUT_PCIE_VARIABLES)
        with open(template_path, "w") as f:
            f.write(INPUT_PDDF_DEVICE_TEMPLATE)
        with open(platform_json_path, "w") as f:
            f.write(INPUT_PLATFORM_JSON)
        with open(feature_flags_path, "w") as f:
            f.write(INPUT_FEATURE_FLAGS)

        def render():
            result = runner.invoke(
                gen_cli_module.pddf_device_json_base,
                [
                    f"--template_filepath={template_path}",
                    f"--vars_filepath={vars_path}",
                    f"--platform_json_filepath={platform_json_path}",
                    f"--feature_flags_filepath={feature_flags_path}",
                    f"--output_filepath={output_path}",
                ],
            )
            assert result.exit_code == 0, result.output
            with open(output_path) as f:
                return f.read()

        # Revision 0x304 -> 0x304 <= 0x304 is True -> packed 0xc4 branch.
        monkeypatch.setattr(fpga_lib, "read_32", lambda bdf, offset: 0x304)
        assert '"attr_offset": "0xc4"' in render()

        # Revision 0x305 -> False -> per-fan 0x250 (else) branch.
        monkeypatch.setattr(fpga_lib, "read_32", lambda bdf, offset: 0x305)
        assert '"attr_offset": "0x250"' in render()


def test_generate_pddf_device_json_resolves_device_version_flag(gen_cli_module, monkeypatch):
    """A `{% if flag %}` gated on the Device Version reads the same value the
    template sees as `device_version`."""
    from nexthop import nexthop_device_info

    INPUT_PDDF_DEVICE_TEMPLATE = textwrap.dedent(
        """
        {
          "FPGA": {
            "pwr_cycle_reg_offset": "{% if SWITCH_HOST_REBOOT %}0x60{% else %}0x8{% endif %}",
            "device_version": {{ device_version }}
          }
        }
        """
    )
    INPUT_PCIE_VARIABLES = textwrap.dedent(
        """
        - name: "cpu_card_fpga_bdf"
          lookup_command: "echo 03 | xargs printf '0000:%s:00.0'"
        """
    )
    INPUT_FEATURE_FLAGS = textwrap.dedent(
        """
        [
          {
            "name": "SWITCH_HOST_REBOOT",
            "source": "onie_device_version",
            "comparison": "GREATER_THAN_OR_EQUAL",
            "version": "0x3"
          }
        ]
        """
    )
    INPUT_PLATFORM_JSON = '{"chassis": {"name": "NH-4210-F"}}'

    monkeypatch.setattr(nexthop_device_info, "get_device_version", lambda: 3)
    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        vars_path = os.path.join(temp_dir, "pcie-variables.yaml")
        template_path = os.path.join(temp_dir, "pddf-device.json.j2")
        platform_json_path = os.path.join(temp_dir, "platform.json")
        feature_flags_path = os.path.join(temp_dir, "feature-flags.json")
        output_path = os.path.join(temp_dir, "pddf-device.json")
        for path, text in [
            (vars_path, INPUT_PCIE_VARIABLES),
            (template_path, INPUT_PDDF_DEVICE_TEMPLATE),
            (platform_json_path, INPUT_PLATFORM_JSON),
            (feature_flags_path, INPUT_FEATURE_FLAGS),
        ]:
            with open(path, "w") as f:
                f.write(text)

        result = runner.invoke(
            gen_cli_module.pddf_device_json_base,
            [
                f"--template_filepath={template_path}",
                f"--vars_filepath={vars_path}",
                f"--platform_json_filepath={platform_json_path}",
                f"--feature_flags_filepath={feature_flags_path}",
                f"--output_filepath={output_path}",
            ],
        )
        assert result.exit_code == 0, result.output
        with open(output_path) as f:
            output = json.load(f)
    assert output == {"FPGA": {"pwr_cycle_reg_offset": "0x60", "device_version": 3}}


def test_generate_pd_plugin_json_resolves_feature_flag(gen_cli_module, monkeypatch):
    """End-to-end through the command: a `{% if flag %}` in pd-plugin.json.j2 is
    resolved from feature-flags.json by reading the FPGA revision register. The
    register read is mocked, so the rendered branch tracks the flag's truth."""
    from nexthop import fpga_lib

    INPUT_PD_PLUGIN_TEMPLATE = textwrap.dedent(
        """
        {
          "DPM": {
            "cpu_card": {
              "dpm_signal_to_fault_cause": [
        {%- if CPUCARD_FPGA_WATCHDOG_SUPPORTED %}
                { "pdio_value": "0x4000", "hw_cause": "WATCHDOG" }
        {%- else %}
                { "pdio_value": "0x4000", "hw_cause": "THERMTRIP_L" }
        {%- endif %}
              ]
            }
          }
        }
        """
    )
    INPUT_PCIE_VARIABLES = textwrap.dedent(
        """
        - name: "cpu_card_fpga_bdf"
          lookup_command: "echo 03 | xargs printf '0000:%s:00.0'"
        """
    )
    INPUT_FEATURE_FLAGS = textwrap.dedent(
        """
        [
          {
            "name": "CPUCARD_FPGA_WATCHDOG_SUPPORTED",
            "source": "fpga_version",
            "bdf_var": "cpu_card_fpga_bdf",
            "reg_offset": "0x0",
            "mask": "0xff",
            "comparison": "GREATER_THAN_OR_EQUAL",
            "version": "0xe"
          }
        ]
        """
    )

    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        vars_path = os.path.join(temp_dir, "pcie-variables.yaml")
        template_path = os.path.join(temp_dir, "pd-plugin.json.j2")
        feature_flags_path = os.path.join(temp_dir, "feature-flags.json")
        output_path = os.path.join(temp_dir, "pd-plugin.json")

        with open(vars_path, "w") as f:
            f.write(INPUT_PCIE_VARIABLES)
        with open(template_path, "w") as f:
            f.write(INPUT_PD_PLUGIN_TEMPLATE)
        with open(feature_flags_path, "w") as f:
            f.write(INPUT_FEATURE_FLAGS)

        def render():
            result = runner.invoke(
                gen_cli_module.pd_plugin_json,
                [
                    f"--template_filepath={template_path}",
                    f"--vars_filepath={vars_path}",
                    f"--feature_flags_filepath={feature_flags_path}",
                    f"--output_filepath={output_path}",
                ],
            )
            assert result.exit_code == 0, result.output
            with open(output_path) as f:
                return f.read()

        # Revision 0xe -> 0xe >= 0xe is True -> CPU FPGA watchdog fault vector.
        monkeypatch.setattr(fpga_lib, "read_32", lambda bdf, offset: 0xE)
        assert '"hw_cause": "WATCHDOG"' in render()

        # Revision 0xd -> False -> legacy (else) fault vector.
        monkeypatch.setattr(fpga_lib, "read_32", lambda bdf, offset: 0xD)
        assert '"hw_cause": "THERMTRIP_L"' in render()


def test_generate_pd_plugin_json_raises_when_user_input_template_not_found(gen_cli_module):
    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        template_path = os.path.join(temp_dir, "non-existent-pd-plugin.json.j2")
        output_path = os.path.join(temp_dir, "pd-plugin.json")

        # When
        result = runner.invoke(
            gen_cli_module.pd_plugin_json,
            [
                f"--template_filepath={template_path}",
                f"--output_filepath={output_path}",
            ],
        )

        # Then
        assert result.exit_code == click.BadParameter.exit_code
        assert not os.path.exists(output_path)


def test_generate_pcie_yaml_success(gen_cli_module):
    INPUT_PCIE_TEMPLATE = textwrap.dedent(
        """
        - bus: '00'
          dev: '00'
          fn: '0'
          id: 14b5
          name: 'Host bridge: Advanced Micro Devices, Inc. [AMD] Family 17h-19h PCIe Root Complex (rev 01)'
        {%- if has_pci_bridge_00_01_1 == 'true' %}
        - bus: '00'
          dev: '01'
          fn: '1'
          id: 14b8
          name: 'PCI bridge: Advanced Micro Devices, Inc. [AMD] Family 17h-19h PCIe GPP Bridge'
        {%- endif %}
        {%- if has_pci_bridge_00_02_3 == 'true' %}
        - bus: '00'
          dev: '02'
          fn: '3'
          id: 14ba
          name: 'PCI bridge: Advanced Micro Devices, Inc. [AMD] Family 17h-19h PCIe GPP Bridge'
        {%- endif %}
        - bus: '{{asic_bus}}'
          dev: '00'
          fn: '0'
          id: f900
          name: 'Ethernet controller: Broadcom Inc. and subsidiaries BCM78900 Switch ASIC [Tomahawk5] (rev 11)'
        - bus: '{{cpu_card_fpga_bus}}'
          dev: '00'
          fn: '0'
          id: '7011'
          name: 'Serial controller: Xilinx Corporation 7-Series FPGA Hard PCIe block (AXI/debug)'
        - bus: '{{switchcard_fpga_bus}}'
          dev: '00'
          fn: '0'
          id: '7012'
          name: 'Serial controller: Xilinx Corporation Device 7012'
        - bus: '{{nvme_bus}}'
          dev: '00'
          fn: '0'
          id: 110b
          name: 'Non-Volatile memory controller: ATP ELECTRONICS INC Device 110b (rev 03)'
        - bus: '{{amd_soc_group_1_bus}}'
          dev: '00'
          fn: '0'
          id: 145a
          name: 'Non-Essential Instrumentation [1300]: Advanced Micro Devices, Inc. [AMD/ATI] Dummy Function (absent graphics controller)'
        - bus: '{{amd_soc_group_2_bus}}'
          dev: '00'
          fn: '0'
          id: 145a
          name: 'Non-Essential Instrumentation [1300]: Advanced Micro Devices, Inc. [AMD]'
        - bus: '{{amd_soc_group_3_bus}}'
          dev: '00'
          fn: '0'
          id: 161f
          name: 'USB controller: Advanced Micro Devices, Inc. [AMD] Rembrandt USB4 XHCI controller #8'
        """
    )
    INPUT_PCIE_VARIABLES = textwrap.dedent(
        """
        - name: "asic_bus"
          lookup_command: "echo 02"

        - name: "cpu_card_fpga_bus"
          lookup_command: "echo 03"

        - name: "switchcard_fpga_bus"
          lookup_command: "echo 04"

        - name: "nvme_bus"
          lookup_command: "echo 06"

        - name: "amd_soc_group_1_bus"
          lookup_command: "echo e5"

        - name: "amd_soc_group_2_bus"
          lookup_command: "echo e6"

        - name: "amd_soc_group_3_bus"
          lookup_command: "echo e7"

        - name: "has_pci_bridge_00_01_1"
          lookup_command: "echo true"

        - name: "has_pci_bridge_00_02_3"
          lookup_command: "echo false"
        """
    )
    INPUT_PLATFORM_JSON = textwrap.dedent(
        """
        {
          "chassis": {
            "name": "NH-4010-F"
            }
        }
        """
    )
    EXPECTED_PCIE_YAML = textwrap.dedent(
        """
        - bus: '00'
          dev: '00'
          fn: '0'
          id: 14b5
          name: 'Host bridge: Advanced Micro Devices, Inc. [AMD] Family 17h-19h PCIe Root Complex (rev 01)'
        - bus: '00'
          dev: '01'
          fn: '1'
          id: 14b8
          name: 'PCI bridge: Advanced Micro Devices, Inc. [AMD] Family 17h-19h PCIe GPP Bridge'
        - bus: '02'
          dev: '00'
          fn: '0'
          id: f900
          name: 'Ethernet controller: Broadcom Inc. and subsidiaries BCM78900 Switch ASIC [Tomahawk5] (rev 11)'
        - bus: '03'
          dev: '00'
          fn: '0'
          id: '7011'
          name: 'Serial controller: Xilinx Corporation 7-Series FPGA Hard PCIe block (AXI/debug)'
        - bus: '04'
          dev: '00'
          fn: '0'
          id: '7012'
          name: 'Serial controller: Xilinx Corporation Device 7012'
        - bus: '06'
          dev: '00'
          fn: '0'
          id: 110b
          name: 'Non-Volatile memory controller: ATP ELECTRONICS INC Device 110b (rev 03)'
        - bus: 'e5'
          dev: '00'
          fn: '0'
          id: 145a
          name: 'Non-Essential Instrumentation [1300]: Advanced Micro Devices, Inc. [AMD/ATI] Dummy Function (absent graphics controller)'
        - bus: 'e6'
          dev: '00'
          fn: '0'
          id: 145a
          name: 'Non-Essential Instrumentation [1300]: Advanced Micro Devices, Inc. [AMD]'
        - bus: 'e7'
          dev: '00'
          fn: '0'
          id: 161f
          name: 'USB controller: Advanced Micro Devices, Inc. [AMD] Rembrandt USB4 XHCI controller #8'
        """
    )

    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        vars_path = os.path.join(temp_dir, "pcie-variables.yaml")
        template_path = os.path.join(temp_dir, "pcie.yaml.j2")
        platform_json_path = os.path.join(temp_dir, "platform.json")
        output_path = os.path.join(temp_dir, "pcie.yaml")

        # Given
        with open(vars_path, "w") as f:
            f.write(INPUT_PCIE_VARIABLES)
        with open(template_path, "w") as f:
            f.write(INPUT_PCIE_TEMPLATE)
        with open(platform_json_path, "w") as f:
            f.write(INPUT_PLATFORM_JSON)

        # When
        result = runner.invoke(
            gen_cli_module.pcie_yaml,
            [
                f"--template_filepath={template_path}",
                f"--vars_filepath={vars_path}",
                f"--output_filepath={output_path}",
            ],
        )

        # Then
        assert result.exit_code == 0
        assert os.path.exists(output_path)
        with open(output_path, "r") as f:
            generated_content = f.read()
        assert generated_content == EXPECTED_PCIE_YAML


def test_generate_pddf_device_json_skipped_when_default_paths_not_found(gen_cli_module):
    if os.path.exists(
        gen_cli_module.DEFAULT_PDDF_DEVICE_JSON_TEMPLATE_FILEPATH
    ) or os.path.exists(
        gen_cli_module.DEFAULT_PCIE_VARS_FILEPATH
    ) or os.path.exists(
        gen_cli_module.DEFAULT_PLATFORM_JSON_FILEPATH
    ):
        pytest.skip("Default template, vars, or platform.json file exists. Skipping test.")
    runner = CliRunner()

    # Given
    result = runner.invoke(gen_cli_module.pddf_device_json_base)

    # Then
    assert result.exit_code == 0


def test_generate_pcie_yaml_skipped_when_default_files_not_found(gen_cli_module):
    if os.path.exists(
        gen_cli_module.DEFAULT_PCIE_YAML_TEMPLATE_FILEPATH
    ) or os.path.exists(
        gen_cli_module.DEFAULT_PCIE_VARS_FILEPATH
    ) or os.path.exists(
        gen_cli_module.DEFAULT_PLATFORM_JSON_FILEPATH
    ):
        pytest.skip("Default template, vars, or platform.json file exists. Skipping test.")
    runner = CliRunner()

    # Given
    result = runner.invoke(gen_cli_module.pcie_yaml)

    # Then
    assert result.exit_code == 0


def test_generate_pddf_device_json_raises_when_user_input_template_not_found(gen_cli_module):
    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        template_path = os.path.join(temp_dir, "non-existent-pddf-device.json.j2")
        output_path = os.path.join(temp_dir, "pddf-device.json")

        # When
        result = runner.invoke(
            gen_cli_module.pddf_device_json_base,
            [
                f"--template_filepath={template_path}",
                f"--output_filepath={output_path}",
            ],
        )

        # Then
        assert result.exit_code == click.BadParameter.exit_code
        assert not os.path.exists(output_path)


def test_generate_pddf_device_json_raises_when_user_input_vars_not_found(gen_cli_module):
    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        vars_path = os.path.join(temp_dir, "non-existent-pcie-variables.yaml")
        output_path = os.path.join(temp_dir, "pddf-device.json")

        # When
        result = runner.invoke(
            gen_cli_module.pddf_device_json_base,
            [
                f"--vars_filepath={vars_path}",
                f"--output_filepath={output_path}",
            ],
        )

        # Then
        assert result.exit_code == click.BadParameter.exit_code
        assert not os.path.exists(output_path)


def test_generate_pddf_device_json_raises_when_user_input_platform_json_not_found(gen_cli_module):
    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        platform_json_path = os.path.join(temp_dir, "non-existent-platform.json")
        output_path = os.path.join(temp_dir, "pddf-device.json")

        # When
        result = runner.invoke(
            gen_cli_module.pddf_device_json_base,
            [
                f"--platform_json_filepath={platform_json_path}",
                f"--output_filepath={output_path}",
            ],
        )

        # Then
        assert result.exit_code == click.BadParameter.exit_code
        assert not os.path.exists(output_path)


def test_generate_pcie_yaml_raises_when_user_input_template_not_found(gen_cli_module):
    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        template_path = os.path.join(temp_dir, "non-existent-pcie.yaml.j2")
        output_path = os.path.join(temp_dir, "pcie.yaml")

        # When
        result = runner.invoke(
            gen_cli_module.pcie_yaml,
            [
                f"--template_filepath={template_path}",
                f"--output_filepath={output_path}",
            ],
        )

        # Then
        assert result.exit_code == click.BadParameter.exit_code
        assert not os.path.exists(output_path)


def test_generate_pcie_yaml_raises_when_user_input_vars_not_found(gen_cli_module):
    runner = CliRunner()
    with tempfile.TemporaryDirectory() as temp_dir:
        vars_path = os.path.join(temp_dir, "non-existent-pcie-variables.yaml")
        output_path = os.path.join(temp_dir, "pcie.yaml")

        # When
        result = runner.invoke(
            gen_cli_module.pcie_yaml,
            [
                f"--vars_filepath={vars_path}",
                f"--output_filepath={output_path}",
            ],
        )

        # Then
        assert result.exit_code == click.BadParameter.exit_code
        assert not os.path.exists(output_path)


def read_json(path):
    return json.loads(path.read_text())


@pytest.fixture
def firmware_platform_dir(tmp_path):
    (tmp_path / "platform_components.json").write_text(
        json.dumps({"chassis": {"NH-5010-F-O64": {"component": {"BIOS": {}, "DPM2": {}, "MGMT_SWITCH": {}}}}}, indent=4)
        + "\n"
    )
    yield tmp_path


def install_bundle(platform_dir, components):
    bundle_dir = platform_dir / "firmware" / "fwpackage"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "platform_components.json").write_text(
        json.dumps({"chassis": {"NH-5010-F": {"component": components}}})
    )
    return bundle_dir


def platform_components_json(gen_cli, platform_dir):
    return CliRunner().invoke(gen_cli.cli, ["platform_components_json", "--platform_dir", str(platform_dir)])


def components(platform_dir):
    return read_json(platform_dir / "platform_components.json")["chassis"]["NH-5010-F-O64"]["component"]


def test_platform_components_json_points_at_the_installed_bundle(gen_cli_module, firmware_platform_dir):
    bundle_dir = install_bundle(
        firmware_platform_dir,
        {"BIOS": {}, "DPM2": {"firmware": "dpm.tar", "version": "cfg0.7"}, "NOT_IN_IMAGE": {"firmware": "x", "version": "1"}},
    )

    assert platform_components_json(gen_cli_module, firmware_platform_dir).exit_code == 0
    assert components(firmware_platform_dir) == {
        "BIOS": {},
        "DPM2": {"firmware": os.path.join(os.path.realpath(bundle_dir), "dpm.tar"), "version": "cfg0.7"},
        "MGMT_SWITCH": {},
    }


def test_platform_components_json_follows_the_platform_symlink(gen_cli_module, firmware_platform_dir, tmp_path_factory):
    install_bundle(firmware_platform_dir, {"DPM2": {"firmware": "dpm.tar", "version": "cfg0.7"}})
    link = tmp_path_factory.mktemp("link") / "platform"
    os.symlink(firmware_platform_dir, link)

    assert platform_components_json(gen_cli_module, link).exit_code == 0
    assert components(firmware_platform_dir)["DPM2"]["firmware"] == os.path.join(
        os.path.realpath(firmware_platform_dir), "firmware", "fwpackage", "dpm.tar"
    )


def test_platform_components_json_without_a_bundle_leaves_the_file_untouched(gen_cli_module, firmware_platform_dir):
    before = (firmware_platform_dir / "platform_components.json").read_text()

    assert platform_components_json(gen_cli_module, firmware_platform_dir).exit_code == 0
    assert (firmware_platform_dir / "platform_components.json").read_text() == before


def test_platform_components_json_clears_entries_after_the_bundle_is_removed(gen_cli_module, firmware_platform_dir):
    bundle_dir = install_bundle(firmware_platform_dir, {"DPM2": {"firmware": "dpm.tar", "version": "cfg0.7"}})
    platform_components_json(gen_cli_module, firmware_platform_dir)
    (bundle_dir / "platform_components.json").unlink()

    assert platform_components_json(gen_cli_module, firmware_platform_dir).exit_code == 0
    assert components(firmware_platform_dir) == {"BIOS": {}, "DPM2": {}, "MGMT_SWITCH": {}}


def test_platform_components_json_follows_a_bundle_upgrade(gen_cli_module, firmware_platform_dir):
    install_bundle(firmware_platform_dir, {"DPM2": {"firmware": "dpm.tar", "version": "cfg0.5"}})
    platform_components_json(gen_cli_module, firmware_platform_dir)
    install_bundle(firmware_platform_dir, {"BIOS": {"firmware": "bios.bin", "version": "7.5"}})

    assert platform_components_json(gen_cli_module, firmware_platform_dir).exit_code == 0
    result = components(firmware_platform_dir)
    assert result["DPM2"] == {}
    assert result["BIOS"]["version"] == "7.5"


def test_platform_components_json_malformed_bundle_leaves_the_file_untouched(gen_cli_module, firmware_platform_dir):
    bundle_dir = install_bundle(firmware_platform_dir, {})
    (bundle_dir / "platform_components.json").write_text("{")
    before = (firmware_platform_dir / "platform_components.json").read_text()

    assert platform_components_json(gen_cli_module, firmware_platform_dir).exit_code == 0
    assert (firmware_platform_dir / "platform_components.json").read_text() == before
