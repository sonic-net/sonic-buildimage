#!/usr/bin/env python3
"""Check carried-forward FEATURE settings using the target image's rules."""

import argparse
import json
import os
import re
import subprocess
import sys
from itertools import chain
from pathlib import Path

from feature_config import FEATURE_FIELDS, supports_feature_value

GOLDEN_CONFIG = "golden_config_db.json"
SKIP_LIVE_VARIABLE = "SONIC_FEATURE_PREFLIGHT_SKIP_LIVE"


class PreflightError(Exception):
    """A configuration source could not be checked."""


class LiveConfigError(PreflightError):
    """The running configuration database could not be checked."""


def read_json_object(path):
    try:
        with path.open(encoding="utf-8") as file:
            config = json.load(file)
    except (OSError, ValueError) as error:
        raise PreflightError("Cannot read {} as JSON".format(path)) from error
    if not isinstance(config, dict):
        raise PreflightError("{}: expected a configuration object".format(path))
    return config


def golden_tables(path):
    # config-setup carries this file forward and applies it over minigraph-generated config.
    # Multi-ASIC files hold one configuration object per scope instead of top-level tables.
    config = read_json_object(path)
    if "FEATURE" in config:
        yield str(path), config["FEATURE"]
    for scope in sorted(name for name in config if name == "localhost" or re.fullmatch(r"asic[0-9]+", name)):
        section = config[scope]
        if not isinstance(section, dict):
            raise PreflightError("{} ({}): expected a configuration object".format(path, scope))
        if "FEATURE" in section:
            yield "{} ({})".format(path, scope), section["FEATURE"]


def saved_tables(config_dir):
    for path in sorted(config_dir.iterdir()):
        if re.fullmatch(r"config_db[0-9]*\.json", path.name):
            yield str(path), read_json_object(path).get("FEATURE", {})
        elif path.name == GOLDEN_CONFIG:
            yield from golden_tables(path)


def read_command_json(label, command, empty):
    try:
        result = subprocess.run(command, capture_output=True, encoding="utf-8", check=True, timeout=30)
        return json.loads(result.stdout) if result.stdout.strip() else empty
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise LiveConfigError("Cannot read {}".format(label)) from error


def live_tables():
    namespaces = read_command_json("ASIC namespaces", ["ip", "-j", "netns", "list"], [])
    if not isinstance(namespaces, list) or not all(
        isinstance(entry, dict) and isinstance(entry.get("name"), str) for entry in namespaces
    ):
        raise LiveConfigError("Cannot parse ASIC namespaces")
    scopes = [None] + sorted({entry["name"] for entry in namespaces if re.fullmatch(r"asic[0-9]+", entry["name"])})
    for namespace in scopes:
        label = "live CONFIG_DB ({})".format(namespace or "host")
        command = ["sonic-cfggen"] + (["-n", namespace] if namespace else []) + ["-d", "--var-json", "FEATURE"]
        table = read_command_json(label, command, {})
        if namespace is None and not table:
            raise LiveConfigError("{}: FEATURE is not ready".format(label))
        yield label, table


def unsupported_fields(source, table):
    if not isinstance(table, dict):
        yield "{}: FEATURE is not an object".format(source)
        return
    for feature, fields in sorted(table.items()):
        if not isinstance(fields, dict):
            yield "{}: FEATURE|{} is not an object".format(source, feature)
            continue
        for field in FEATURE_FIELDS:
            if field not in fields:
                continue
            value = fields[field]
            if field != "state" and isinstance(value, bool):
                value = str(value)
            if not supports_feature_value(feature, field, value):
                yield "{}: FEATURE|{} field {}".format(source, feature, field)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", type=Path, default=Path("/etc/sonic"))
    args = parser.parse_args(argv)
    skip_live = os.environ.get(SKIP_LIVE_VARIABLE) == "1"
    if skip_live:
        print("WARNING: {}=1 is set; live CONFIG_DB FEATURE tables are not checked".format(SKIP_LIVE_VARIABLE),
              file=sys.stderr)
    problems = []
    live_failed = False
    try:
        sources = saved_tables(args.config_dir) if skip_live else chain(saved_tables(args.config_dir), live_tables())
        for source, table in sources:
            problems.extend(unsupported_fields(source, table))
    except LiveConfigError as error:
        live_failed = True
        problems.append(str(error))
    except (OSError, PreflightError) as error:
        problems.append(str(error))
    if problems:
        print("FEATURE upgrade preflight failed; fix these entries or resolve read errors before retrying:",
              file=sys.stderr)
        for problem in problems:
            print("  " + problem, file=sys.stderr)
        if live_failed:
            print("If the configuration database cannot be read, set {}=1 to check only saved configuration "
                  "files, for example: sudo {}=1 sonic-installer install <image>".format(
                      SKIP_LIVE_VARIABLE, SKIP_LIVE_VARIABLE), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
