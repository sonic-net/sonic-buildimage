"""Archive the source files used by the selected VS debug components."""
import gzip
import json
from pathlib import Path, PurePosixPath
import sys
import tarfile


def write_archive(sources, output):
    with output.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.PAX_FORMAT) as archive:
            for name, source in sorted(sources.items()):
                path = PurePosixPath(name)
                if path.parts[:1] != ("src",) or ".." in path.parts or path.suffix not in {".c", ".cpp", ".h", ".hpp"}:
                    raise ValueError(f"Invalid debug source path: {name}")
                entry = tarfile.TarInfo(name)
                entry.size = Path(source).stat().st_size
                entry.mode = 0o644
                with open(source, "rb") as stream:
                    archive.addfile(entry, stream)


if __name__ == "__main__":
    write_archive(json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2]))
