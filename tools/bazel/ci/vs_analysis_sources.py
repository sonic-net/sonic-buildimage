"""Stage the VS target's configured source files for Azure static analysis."""

import argparse
from pathlib import Path
import shutil
import sys


# Static analysis consumes source, headers and build definitions. Binary Debian
# payloads and tool archives in the same graph can be several gigabytes each.
SOURCE_SUFFIXES = {
    ".asm", ".bzl", ".c", ".cc", ".cmake", ".cpp", ".cs", ".cxx", ".go", ".h",
    ".hh", ".hpp", ".hxx", ".in", ".inc", ".java", ".js", ".kt", ".lua", ".m4",
    ".mk", ".mod", ".pl", ".proto", ".py", ".pyx", ".rs", ".s", ".sh", ".swift",
    ".toml", ".ts", ".yang",
}
BUILD_FILES = {"BUILD", "BUILD.bazel", "CMakeLists.txt", "Makefile", "meson.build"}


def stage(paths, execroot, destination):
    count = 0
    for entry in paths:
        path = Path(entry.rstrip("\n"))
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"expected an execution-root-relative source: {path}")
        if path.suffix.lower() not in SOURCE_SUFFIXES and path.name not in BUILD_FILES:
            continue
        source = execroot / path
        if not source.is_file():
            raise FileNotFoundError(source)
        output = destination / path
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, output)
        count += 1
    if not count:
        raise ValueError("the configured VS graph returned no analysis sources")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("execroot", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(f"Exported {stage(sys.stdin, args.execroot, args.destination)} configured VS sources")
