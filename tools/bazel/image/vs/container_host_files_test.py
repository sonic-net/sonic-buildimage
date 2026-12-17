"""Compare selected host overlays with the original Make container declarations."""
import argparse
from pathlib import Path
import re
import tarfile


def expected_files(rules, sources, selected):
    expected = {}
    for rule in rules:
        text = rule.read_text()
        stems = dict(re.findall(r"^(\w+)_STEM\s*[:?]?=\s*(docker-[\w-]+)\s*$", text, re.M))
        for line in text.splitlines():
            if "_BASE_IMAGE_FILES" not in line or line.lstrip().startswith("#"):
                continue
            record = re.fullmatch(r"\$\((\w+)\)_BASE_IMAGE_FILES\s*\+=\s*(\S+):/(\S+)", line)
            assert record, f"unrecognized Make host file in {rule}: {line}"
            variable, source, destination = record.groups()
            owner = stems[variable]
            if owner not in selected:
                continue
            if destination == "etc/monit/conf.d":
                destination += "/" + source
            # Make preserves these checked-in files' non-executable modes.
            mode = 0o644 if source.startswith("monit_") or source == "natctl" else 0o755
            assert destination not in expected, destination
            expected[destination] = (0, 0, mode, sources[owner, source].read_bytes())
    return expected


def main():
    parser = argparse.ArgumentParser()
    for name in ("rules", "sources", "archives"):
        parser.add_argument("--" + name, nargs="+", required=True)
    parser.add_argument("--image-reference", action="append", required=True)
    args = parser.parse_args()
    sources = {
        (path.parent.parent.name, path.name): path for path in map(Path, args.sources)
    }
    # The installer strips the debug suffix before looking up _BASE_IMAGE_FILES.
    selected = {ref.split("=", 1)[1].removesuffix("-dbg") for ref in args.image_reference}
    expected = expected_files(map(Path, args.rules), sources, selected)
    actual = {}
    for archive_path in args.archives:
        with tarfile.open(archive_path) as archive:
            for entry in archive:
                path = entry.name.removeprefix("./")
                assert entry.isfile() and path not in actual, (archive_path, path)
                actual[path] = (entry.uid, entry.gid, entry.mode, archive.extractfile(entry).read())
    assert actual.keys() == expected.keys(), actual.keys() ^ expected.keys()
    for path, values in expected.items():
        assert actual[path] == values, path
    print(f"Validated {len(expected)} Make container host files for {len(selected)} installed images")


if __name__ == "__main__":
    main()
