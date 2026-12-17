#!/usr/bin/env python3
"""Check native Make cache reuse across isolated source checkouts, without DEBs."""

import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]


class PackageCacheTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "shared-cache"
        self.cache.mkdir()
        commands = self.root / "commands"
        commands.mkdir()
        # Make's cache changes permissions through sudo. All fixture files are
        # already ours, so exercise chmod without requiring privileged tests.
        sudo = commands / "sudo"
        sudo.write_text('#!/bin/sh\n[ "$1" = chmod ] || exit 99\nexec "$@"\n')
        sudo.chmod(0o755)
        self.environment = {**os.environ, "PATH": str(commands) + os.pathsep + os.environ["PATH"]}

    def workspace(self, name, content=b"first source contents\n", companions=False):
        directory = self.root / name
        directory.mkdir()
        (directory / "target").mkdir()
        (directory / "rules").mkdir()
        (directory / "rules" / "fixture.dep").write_text("# One declared fixture below.\n")
        (directory / "source.txt").write_bytes(content)
        # Include the complete production framework: it generates the flags
        # and dependency hashes and executes its real LOAD_CACHE/SAVE_CACHE.
        # The only producer is a file copy; no package builder is involved.
        makefile = """SHELL := /bin/bash
.SHELLFLAGS := -ec
.ONESHELL:
.SECONDEXPANSION:
.DEFAULT_GOAL := target/artifact.bin
RULES_PATH := rules
TARGET_PATH := target
FILES_PATH := target
SONIC_MAKE_FILES := artifact.bin
SONIC_DPKG_CACHE_METHOD := rwcache
SONIC_BUILD_QUIETER := 1
CONFIGURED_PLATFORM := vs
CONFIGURED_ARCH := amd64
BLDENV := trixie
SLAVE_BASE_TAG := test-trixie-v1
artifact.bin_CACHE_MODE := GIT_CONTENT_SHA
artifact.bin_DEP_FILES := source.txt
artifact.bin_DEP_FLAGS = $(SONIC_COMMON_FLAGS_LIST)
{companion_metadata}
include {cache_makefile}

target/artifact.bin: target/artifact.bin.dep
\t$(call LOAD_CACHE,artifact.bin,$@)
\tif [ -z '$(artifact.bin_CACHE_LOADED)' ]; then
\t  cp source.txt $@
\t  {companion_producer}
\t  echo produced >> producer.log
\t  $(call SAVE_CACHE,artifact.bin,$@)
\tfi
""".format(
            cache_makefile=ROOT / "Makefile.cache",
            companion_metadata=("artifact.bin_DERIVED_DEBS := derived.bin\n"
                                "artifact.bin_EXTRA_DEBS := extra.bin" if companions else ""),
            companion_producer=("cp source.txt target/derived.bin\n"
                                "\t  cp source.txt target/extra.bin" if companions else ":"),
        )
        (directory / "Makefile").write_text(makefile)
        for command in (
            ["git", "init", "--quiet"],
            ["git", "add", "Makefile", "rules", "source.txt"],
            ["git", "-c", "user.name=Cache Test", "-c", "user.email=cache-test@example.invalid",
             "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "Cache fixture"],
        ):
            subprocess.run(command, cwd=directory, env=self.environment,
                           check=True, capture_output=True, text=True)
        return directory

    def run_make(self, workspace, *settings):
        return subprocess.run(
            ["make", "--no-print-directory", "SONIC_DPKG_CACHE_DIR=" + str(self.cache), *settings],
            cwd=workspace, env=self.environment, capture_output=True, text=True,
        )

    def build(self, workspace, *settings):
        result = self.run_make(workspace, *settings)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((workspace / "target/artifact.bin").read_bytes(),
                         (workspace / "source.txt").read_bytes())
        return (workspace / "target/artifact.bin.log").read_text()

    def test_fresh_run_reuses_cache_and_changed_inputs_rebuild(self):
        first = self.workspace("run-one")
        self.assertIn("[ CACHE::SAVED ]", self.build(first))
        self.assertEqual((first / "producer.log").read_text(), "produced\n")
        original_entries = set(self.cache.glob("*.tgz"))
        self.assertEqual(len(original_entries), 1)

        second = self.workspace("run-two")
        self.assertIn("[ CACHE::LOADED ]", self.build(second))
        self.assertFalse((second / "producer.log").exists(), "cache hit reran the producer")
        self.assertEqual(set(self.cache.glob("*.tgz")), original_entries)

        changed = self.workspace("changed-source", b"new source contents\n")
        log = self.build(changed)
        self.assertIn("[ CACHE::SAVED ]", log)
        self.assertNotIn("[ CACHE::LOADED ]", log)
        self.assertEqual((changed / "producer.log").read_text(), "produced\n")
        source_entries = set(self.cache.glob("*.tgz"))
        self.assertEqual(len(source_entries - original_entries), 1)

        changed_flags = self.workspace("changed-architecture")
        log = self.build(changed_flags, "CONFIGURED_ARCH=arm64")
        self.assertIn("[ CACHE::SAVED ]", log)
        self.assertNotIn("[ CACHE::LOADED ]", log)
        self.assertEqual((changed_flags / "producer.log").read_text(), "produced\n")
        self.assertEqual(len(set(self.cache.glob("*.tgz")) - source_entries), 1)

        changed_slave = self.workspace("changed-slave")
        log = self.build(changed_slave, "SLAVE_BASE_TAG=test-trixie-v2")
        self.assertIn("[ CACHE::SAVED ]", log)
        self.assertNotIn("[ CACHE::LOADED ]", log)
        self.assertEqual((changed_slave / "producer.log").read_text(), "produced\n")

    def test_corrupt_restore_leaves_no_partial_outputs_for_retry(self):
        content = os.urandom(256 * 1024)
        first = self.workspace("producer", content, companions=True)
        self.build(first)
        cache = next(self.cache.glob("*.tgz"))
        cached_bytes = cache.read_bytes()
        for damage in ("partial", "footer"):
            with self.subTest(damage=damage):
                second = self.workspace(damage, content, companions=True)
                # Preserve a preexisting companion if extraction fails.
                derived = second / "target/derived.bin"
                derived.write_bytes(b"existing companion")
                cache.write_bytes(cached_bytes[:len(cached_bytes) // 2] if damage == "partial"
                                  else cached_bytes[:-8])
                for attempt in range(2):
                    failed = self.run_make(second)
                    self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
                    self.assertFalse((second / "target/artifact.bin").exists(), attempt)
                    self.assertFalse((second / "target/extra.bin").exists(), attempt)
                    self.assertEqual(derived.read_bytes(), b"existing companion")
                    self.assertFalse(list((second / "target").glob(".cache-restore.*")))
                cache.write_bytes(cached_bytes)
                self.assertIn("[ CACHE::LOADED ]", self.build(second))
                for name in ("derived.bin", "extra.bin"):
                    self.assertEqual((second / "target" / name).read_bytes(), content)
                self.assertFalse((second / "producer.log").exists())

    def test_missing_cache_members_never_publish_outputs(self):
        first = self.workspace("producer", companions=True)
        self.build(first)
        cache = next(self.cache.glob("*.tgz"))
        cached_bytes = cache.read_bytes()
        for missing in ("all", "target/extra.bin", "target/artifact.bin.cached.log"):
            with self.subTest(missing=missing):
                second = self.workspace("missing-" + missing.replace("/", "-"), companions=True)
                with tarfile.open(fileobj=io.BytesIO(cached_bytes), mode="r:gz") as source:
                    with tarfile.open(cache, mode="w:gz") as destination:
                        for member in source.getmembers():
                            if missing != "all" and member.name != missing:
                                destination.addfile(member, source.extractfile(member))
                for attempt in range(2):
                    failed = self.run_make(second)
                    self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
                    for name in ("artifact.bin", "derived.bin", "extra.bin"):
                        self.assertFalse((second / "target" / name).exists(), (attempt, name))
                    self.assertFalse(list((second / "target").glob(".cache-restore.*")))

    def test_failed_cache_write_never_publishes_partial_entry(self):
        tar = self.root / "commands/tar"
        tar.write_text("""#!/bin/sh
if [ "$3" = -mczvf ] && [ "$CACHE_WRITE_FAIL" = y ]; then
    printf partial > "$4"
    exit 1
fi
exec /usr/bin/tar "$@"
""")
        tar.chmod(0o755)
        for existing in (False, True):
            with self.subTest(existing=existing):
                self.cache = self.root / ("cache-existing" if existing else "cache-new")
                self.cache.mkdir()
                workspace = self.workspace("writer-" + str(existing))
                if existing:
                    self.build(workspace)
                    cache = next(self.cache.glob("*.tgz"))
                    cached_bytes = cache.read_bytes()
                    (workspace / "target/artifact.bin").unlink()
                self.environment["CACHE_WRITE_FAIL"] = "y"
                failed = self.run_make(workspace, "SONIC_DPKG_CACHE_METHOD=wcache")
                self.environment.pop("CACHE_WRITE_FAIL")
                self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
                if existing:
                    self.assertEqual(cache.read_bytes(), cached_bytes)
                else:
                    self.assertFalse(list(self.cache.glob("*.tgz")))
                self.assertFalse(list(self.cache.glob(".*.tmp.*")))

    def test_empty_and_minimal_artifacts_round_trip(self):
        for index, content in enumerate((b"", b"x")):
            with self.subTest(content=content):
                first = self.workspace("producer-" + str(index), content, companions=True)
                self.assertIn("[ CACHE::SAVED ]", self.build(first))
                second = self.workspace("consumer-" + str(index), content, companions=True)
                self.assertIn("[ CACHE::LOADED ]", self.build(second))
                for name in ("derived.bin", "extra.bin"):
                    self.assertEqual((second / "target" / name).read_bytes(), content)
                self.assertFalse((second / "producer.log").exists())


if __name__ == "__main__":
    unittest.main()
