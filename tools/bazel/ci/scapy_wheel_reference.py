"""Run Scapy's owner test against the VS wheel with reproducible reference inputs."""

import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile


def prepare_reference(setup, destination):
    """Restore Git modes on the package data in the private setuptools input tree."""
    shutil.copytree(setup.parent, destination)
    # Setuptools copies these files with the permissions from the checkout.
    # Git records both as 100644, but a runner's repository cache can add
    # group write permission. Leave the shared cache and VS wheel untouched.
    for name in ("scapy/py.typed", "doc/scapy.1"):
        (destination / name).chmod(0o644)
    return destination / setup.name


if __name__ == "__main__":
    # Preserve the owner's mode and wheel arguments. Only its source directory
    # changes, so all of its payload, permission and runtime checks still run.
    os.umask(0o022)
    with tempfile.TemporaryDirectory() as tmp:
        reference = prepare_reference(Path(sys.argv[3]), Path(tmp) / "source")
        sys.argv[3] = str(reference)
        runpy.run_path(str(Path(__file__).with_name("validation.py")), run_name="__main__")
