"""Convert an already installed QCOW2 into the dynamically allocated Azure VHDX."""

import argparse
from pathlib import Path
import subprocess
import tempfile


def convert(disk, output, qemu_img, pigz):
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        qcow2 = Path(scratch) / "installed.qcow2"
        with qcow2.open("wb") as decoded:
            subprocess.run([pigz, "-dc", disk], stdout=decoded, check=True)
        compress = output.suffix == ".gz"
        vhdx = Path(scratch) / "converted.vhdx" if compress else output
        subprocess.run([qemu_img, "convert", "-f", "qcow2", "-O", "vhdx",
                        "-o", "subformat=dynamic", qcow2, vhdx], check=True)
        if compress:
            with output.open("wb") as archive:
                subprocess.run([pigz, "-nc", vhdx], stdout=archive, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("disk", "output", "qemu-img", "pigz"):
        parser.add_argument("--" + option, type=Path, required=True)
    options = parser.parse_args()
    convert(options.disk, options.output, options.qemu_img, options.pigz)
