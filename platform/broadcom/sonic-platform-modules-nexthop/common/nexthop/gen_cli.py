#!/usr/bin/env python3

# Copyright 2025 Nexthop Systems Inc. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import click
import copy
import json
import os
import sys
import syslog

from typing import Any

from nexthop import feature_flags_lib, gen_lib, pcie_lib
from sonic_py_common import device_info

PLATFORM_FOLDER = "/usr/share/sonic/platform"
PDDF_FOLDER = "/usr/share/sonic/platform/pddf"

DEFAULT_PCIE_VARS_FILEPATH = f"{PLATFORM_FOLDER}/pcie-variables.yaml"
DEFAULT_PLATFORM_JSON_FILEPATH = f"{PLATFORM_FOLDER}/platform.json"
JSON_INDENT = 4
FIRMWARE_BUNDLE_SUBDIR = "firmware/fwpackage"

DEFAULT_PDDF_DEVICE_JSON_TEMPLATE_FILEPATH = f"{PDDF_FOLDER}/pddf-device.json.j2"
DEFAULT_PDDF_DEVICE_JSON_OUTPUT_FILEPATH = f"{PDDF_FOLDER}/pddf-device.json.base"
# Optional artifact: present only for platforms that declare FPGA-version or
# Device-Version feature flags. Each flag is evaluated at boot and exposed as a
# Jinja boolean for pddf-device.json.j2 and pd-plugin.json.j2.
DEFAULT_FEATURE_FLAGS_FILEPATH = f"{PDDF_FOLDER}/feature-flags.json"

DEFAULT_PD_PLUGIN_JSON_TEMPLATE_FILEPATH = f"{PDDF_FOLDER}/pd-plugin.json.j2"
DEFAULT_PD_PLUGIN_JSON_OUTPUT_FILEPATH = f"{PDDF_FOLDER}/pd-plugin.json"

DEFAULT_PCIE_YAML_TEMPLATE_FILEPATH = f"{PLATFORM_FOLDER}/pcie.yaml.j2"
DEFAULT_PCIE_YAML_OUTPUT_FILEPATH = f"{PLATFORM_FOLDER}/pcie.yaml"


def check_file_exists_if_not_default(filepath: str, default_filepath: str, param_name: str):
    if filepath != default_filepath and not os.path.isfile(filepath):
        raise click.BadParameter(f"{filepath} does not exist.", param_hint=param_name)

def generate_file_from_jinja2_template(
    template_filepath: str, variables: dict[str, Any], output_filepath: str
):
    gen_lib.write_atomically(
        gen_lib.render(template_filepath, variables), output_filepath
    )
    syslog.syslog(syslog.LOG_INFO, f"Successfully generated {output_filepath}")

def get_model_name(platform_json_filepath):
    try:
        with open(platform_json_filepath, 'r') as file:
            platform_data = json.load(file)
            return platform_data["chassis"]["name"]
    except FileNotFoundError:
        syslog.syslog(syslog.LOG_ERR, f"Error: Platform JSON file not found at {platform_json_filepath}")
        return None
    except json.JSONDecodeError:
        syslog.syslog(syslog.LOG_ERR, f"Error: Invalid JSON format in {platform_json_filepath}")
        return None
    except KeyError as e:
        syslog.syslog(syslog.LOG_ERR, f"Error: Missing key {e} in platform JSON data from {platform_json_filepath}")
        return None


def single_chassis(data: dict) -> dict:
    chassis = data["chassis"]
    if len(chassis) != 1:
        raise ValueError(f"expected exactly one chassis entry, found {len(chassis)}")
    return next(iter(chassis.values()))


def set_installed_firmware(platform_dir: str) -> None:
    path = os.path.join(platform_dir, "platform_components.json")
    firmware_dir = os.path.join(platform_dir, FIRMWARE_BUNDLE_SUBDIR)
    bundle_path = os.path.join(firmware_dir, "platform_components.json")
    if not os.path.isfile(path):
        return
    try:
        with open(path) as f:
            shipped = json.load(f)
        bundle_components = {}
        if os.path.isfile(bundle_path):
            with open(bundle_path) as f:
                bundle_components = single_chassis(json.load(f)).get("component", {})
        data = copy.deepcopy(shipped)
        for name, component in single_chassis(data).get("component", {}).items():
            bundle_component = bundle_components.get(name, {})
            if "firmware" in bundle_component:
                component["firmware"] = os.path.join(firmware_dir, bundle_component["firmware"])
                component["version"] = bundle_component["version"]
            elif component.get("firmware", "").startswith(firmware_dir + os.sep):
                del component["firmware"]
                component.pop("version", None)
        if data == shipped:
            return
        gen_lib.write_atomically(json.dumps(data, indent=JSON_INDENT) + "\n", path)
        syslog.syslog(syslog.LOG_INFO, f"Updated firmware entries in {path} from {bundle_path}")
    except Exception as e:  # noqa: BLE001
        syslog.syslog(syslog.LOG_ERR, f"Failed to set installed firmware in {path}: {e}")


@click.group()
def cli():
    pass


@cli.command("platform_components_json")
@click.option(
    "--platform_dir",
    type=click.Path(exists=False),
    default=PLATFORM_FOLDER,
    help="The platform directory holding platform_components.json and, optionally, firmware/.",
)
def platform_components_json(platform_dir):
    set_installed_firmware(os.path.realpath(platform_dir))


# Computes variables from pcie-variables.yaml and feeds them to
# pddf-device.json.j2 to generate pddf-device.json.base
#
# Original motivation: pddf-device.json contains hardcoded PCIe
# address of each FPGA, but the PCIe address of each FPGA can only be
# determined after boot. Therefore we use pcie-variables.yaml to get variables
# at runtime and fill them in pddf-device.json.j2 template.
@cli.command("pddf_device_json_base")
@click.option(
    "--template_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PDDF_DEVICE_JSON_TEMPLATE_FILEPATH,
    help="Filepath to the jinja2 template for generating pddf-device.json.base.",
)
@click.option(
    "--vars_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PCIE_VARS_FILEPATH,
    help="Filepath to the yaml file containing variables to be substituted in the template.",
)
@click.option(
    "--platform_json_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PLATFORM_JSON_FILEPATH,
    help="Filepath to the platform.json file.",
)
@click.option(
    "--feature_flags_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_FEATURE_FLAGS_FILEPATH,
    help="Filepath to feature-flags.json.",
)
@click.option(
    "--output_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PDDF_DEVICE_JSON_OUTPUT_FILEPATH,
    help="Filepath to store the generated pddf-device.json.base. If the file already exists, it will be overwritten.",
)
def pddf_device_json_base(template_filepath, vars_filepath, platform_json_filepath, feature_flags_filepath, output_filepath):
    check_file_exists_if_not_default(template_filepath, DEFAULT_PDDF_DEVICE_JSON_TEMPLATE_FILEPATH, "--template_filepath")
    check_file_exists_if_not_default(vars_filepath, DEFAULT_PCIE_VARS_FILEPATH, "--vars_filepath")
    check_file_exists_if_not_default(platform_json_filepath, DEFAULT_PLATFORM_JSON_FILEPATH, "--platform_json_filepath")
    check_file_exists_if_not_default(feature_flags_filepath, DEFAULT_FEATURE_FLAGS_FILEPATH, "--feature_flags_filepath")
    if not os.path.isfile(template_filepath) or not os.path.isfile(vars_filepath) or not os.path.isfile(platform_json_filepath):
        syslog.syslog(syslog.LOG_INFO, f"Skipping {output_filepath} generation")
        return
    try:
        vars = pcie_lib.get_pcie_variables(vars_filepath)
    except Exception as e:
        syslog.syslog(syslog.LOG_ERR, f"Failed to generate {output_filepath}: {e}")
        sys.exit(1)

    model_name = get_model_name(platform_json_filepath)
    if model_name is None:
        syslog.syslog(syslog.LOG_ERR, f"Skipping {output_filepath} generation due to missing model name.")
        return

    vars["model_name"] = model_name

    platform = device_info.get_platform()
    if platform is None:
        syslog.syslog(syslog.LOG_ERR, f"Skipping {output_filepath} generation due to missing platform.")
        return

    vars["platform"] = platform

    # Evaluate the feature flags (if any) against live hardware and add them as
    # Jinja booleans. Fail loudly rather than render the wrong layout.
    try:
        vars.update(feature_flags_lib.get_feature_flag_variables(feature_flags_filepath, vars))
    except Exception as e:
        syslog.syslog(syslog.LOG_ERR, f"Failed to generate {output_filepath}: {e}")
        sys.exit(1)

    generate_file_from_jinja2_template(template_filepath, vars, output_filepath)


# Computes variables from pcie-variables.yaml plus feature-flags.json and feeds
# them to pd-plugin.json.j2 to generate pd-plugin.json.
#
# Original motivation: the DPM fault-cause vector differs between CPU-card FPGA
# revisions, which are only known after boot.
@cli.command("pd_plugin_json")
@click.option(
    "--template_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PD_PLUGIN_JSON_TEMPLATE_FILEPATH,
    help="Filepath to the jinja2 template for generating pd-plugin.json.",
)
@click.option(
    "--vars_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PCIE_VARS_FILEPATH,
    help="Filepath to the yaml file containing variables to be substituted in the template.",
)
@click.option(
    "--feature_flags_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_FEATURE_FLAGS_FILEPATH,
    help="Filepath to feature-flags.json.",
)
@click.option(
    "--output_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PD_PLUGIN_JSON_OUTPUT_FILEPATH,
    help="Filepath to store the generated pd-plugin.json. If the file already exists, it will be overwritten.",
)
def pd_plugin_json(template_filepath, vars_filepath, feature_flags_filepath, output_filepath):
    check_file_exists_if_not_default(template_filepath, DEFAULT_PD_PLUGIN_JSON_TEMPLATE_FILEPATH, "--template_filepath")
    check_file_exists_if_not_default(vars_filepath, DEFAULT_PCIE_VARS_FILEPATH, "--vars_filepath")
    check_file_exists_if_not_default(feature_flags_filepath, DEFAULT_FEATURE_FLAGS_FILEPATH, "--feature_flags_filepath")
    if not os.path.isfile(template_filepath) or not os.path.isfile(vars_filepath):
        syslog.syslog(syslog.LOG_INFO, f"Skipping {output_filepath} generation")
        return
    try:
        vars = pcie_lib.get_pcie_variables(vars_filepath)
    except Exception as e:
        syslog.syslog(syslog.LOG_ERR, f"Failed to generate {output_filepath}: {e}")
        sys.exit(1)

    # Evaluate the feature flags (if any) against live hardware and add them as
    # Jinja booleans. Fail loudly rather than render the wrong layout.
    try:
        vars.update(feature_flags_lib.get_feature_flag_variables(feature_flags_filepath, vars))
    except Exception as e:
        syslog.syslog(syslog.LOG_ERR, f"Failed to generate {output_filepath}: {e}")
        sys.exit(1)

    generate_file_from_jinja2_template(template_filepath, vars, output_filepath)


# Computes variables from pcie-variables.yaml and feeds them to
# pcie.yaml.j2 to generate pcie.yaml.
#
# Original motivation: pcie.yaml contains hardcoded PCIe
# address of each device, but the PCIe bus of the devices behind
# root ports can only be determined after boot.Therefore we
# use pcie-variables.yaml to get variables at runtime and fill them
# in pcie.yaml.j2 template.
@cli.command("pcie_yaml")
@click.option(
    "--template_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PCIE_YAML_TEMPLATE_FILEPATH,
    help="Filepath to the jinja2 template for generating pcie.yaml.",
)
@click.option(
    "--vars_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PCIE_VARS_FILEPATH,
    help="Filepath to the yaml file containing variables to be substituted in the template.",
)
@click.option(
    "--output_filepath",
    type=click.Path(exists=False),
    default=DEFAULT_PCIE_YAML_OUTPUT_FILEPATH,
    help="Filepath to store the generated pcie.yaml. If the file already exists, it will be overwritten.",
)
def pcie_yaml(template_filepath, vars_filepath, output_filepath):
    check_file_exists_if_not_default(template_filepath, DEFAULT_PCIE_YAML_TEMPLATE_FILEPATH, "--template_filepath")
    check_file_exists_if_not_default(vars_filepath, DEFAULT_PCIE_VARS_FILEPATH, "--vars_filepath")
    if not os.path.isfile(template_filepath) or not os.path.isfile(vars_filepath):
        syslog.syslog(syslog.LOG_INFO, f"Skipping {output_filepath} generation")
        return
    try:
        vars = pcie_lib.get_pcie_variables(vars_filepath)
    except Exception as e:
        syslog.syslog(syslog.LOG_ERR, f"Failed to generate {output_filepath}: {e}")
        sys.exit(1)
    generate_file_from_jinja2_template(template_filepath, vars, output_filepath)


if __name__ == "__main__":
    cli()
