#!/usr/bin/env python3
"""Print a uv lock's name==version pins for one image, markers evaluated for its architecture.

The pip build hook applies them as constraints (hashes cannot be: one turns on --require-hashes).
"""

import argparse
import re
import shlex
import sys

from packaging.markers import Marker
from packaging.utils import canonicalize_name

MACHINES = {"amd64": "x86_64", "arm64": "aarch64", "armhf": "armv7l"}
URL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\s*@\s")
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)\s*(?:;\s*([^\\]+?))?\s*\\?$")


def python_version(text):
    """Return the --python-version=X.Y in the lock's uv header."""
    for line in text.splitlines()[:2]:
        if line.startswith("#    uv pip compile "):
            for arg in shlex.split(line[len("#    "):]):
                if arg.startswith("--python-version="):
                    return arg.partition("=")[2]
    raise ValueError("the lock's header has no --python-version=X.Y")


def pins(text, arch):
    """Yield name==version for each lock entry whose marker holds for the image."""
    version = python_version(text)
    environment = {
        "implementation_name": "cpython", "platform_python_implementation": "CPython",
        "os_name": "posix", "sys_platform": "linux", "platform_system": "Linux",
        "platform_machine": MACHINES[arch], "python_version": version, "python_full_version": version + ".0",
    }
    for line in text.splitlines():
        if not line or line[0] in "# -":
            continue
        match = PIN.match(line)
        if not match and URL.match(line):
            continue  # Make installs name @ url packages from its own wheels.
        if not match:
            raise ValueError(f"unexpected lock line: {line}")
        name, pinned, marker = match.groups()
        if marker is None or Marker(marker).evaluate(environment):
            yield f"{canonicalize_name(name)}=={pinned}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("lock")
    parser.add_argument("arch", choices=sorted(MACHINES))
    options = parser.parse_args()
    with open(options.lock) as lock:
        print("\n".join(pins(lock.read(), options.arch)))


if __name__ == "__main__":
    sys.exit(main())
