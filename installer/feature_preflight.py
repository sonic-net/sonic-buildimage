#!/usr/bin/env python3
"""Check carried-forward FEATURE settings using the target image's rules."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# Runs with the old host's python3 (Python 3.5 on 201911), so avoid newer language features and APIs.
try:
    from feature_config import FEATURE_FIELDS, supports_feature_value
except Exception as error:  # Reported by main() instead of an import traceback.
    FEATURE_RULES_ERROR = error
else:
    FEATURE_RULES_ERROR = None

GOLDEN_CONFIG = "golden_config_db.json"
NETNS_DIR = "/var/run/netns"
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
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=30)
        output = result.stdout.decode("utf-8")
        return json.loads(output) if output.strip() else empty
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise LiveConfigError("Cannot read {}".format(label)) from error


def list_namespaces():
    # "ip netns list" only lists this directory; reading it directly avoids iproute2 version differences
    # such as "ip -j", which older hosts do not support. Only ASIC names are used as command arguments.
    try:
        names = os.listdir(NETNS_DIR)
    except FileNotFoundError:
        return []
    except OSError as error:
        raise LiveConfigError("Cannot read ASIC namespaces") from error
    return sorted(name for name in names if re.fullmatch(r"asic[0-9]+", name))


def live_tables():
    for namespace in [None] + list_namespaces():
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
    checking_live = False
    try:
        if FEATURE_RULES_ERROR is not None:
            raise PreflightError("Cannot load the FEATURE rules shipped with the new image ({})".format(
                type(FEATURE_RULES_ERROR).__name__))
        for source, table in saved_tables(args.config_dir):
            problems.extend(unsupported_fields(source, table))
        if not skip_live:
            checking_live = True
            for source, table in live_tables():
                problems.extend(unsupported_fields(source, table))
    except LiveConfigError as error:
        live_failed = True
        problems.append(str(error))
    except (OSError, PreflightError) as error:
        problems.append(str(error))
    except Exception as error:
        # Fail closed without a traceback; only the exception type is shown so config values are not echoed.
        live_failed = checking_live
        problems.append("Internal error while checking {} ({})".format(
            "live CONFIG_DB" if checking_live else "saved configuration files", type(error).__name__))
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
