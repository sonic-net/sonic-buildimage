"""Exercise package-output registration through the real cache save/load macros."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PackageCacheOutputsTest(unittest.TestCase):
    def test_mft_downloaded_companions_survive_cache_round_trip(self):
        cache = (ROOT / "Makefile.cache").read_text()
        macros = []
        for name in (
            "SAVE_INTO_CACHE", "LOAD_FROM_CACHE",
            "CHECK_RCACHE_ENABLED", "CHECK_WCACHE_ENABLED",
        ):
            start = cache.index(f"define {name}\n")
            end = cache.index("\nendef", start) + len("\nendef")
            macros.append(cache[start:end])
        for platform, arch, recipe in (
            ("mellanox", "amd64", "mft.mk"),
            ("nvidia-bluefield", "arm64", "recipes/mft.mk"),
        ):
            with self.subTest(platform=platform), \
                    tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                for directory in ("target/debs", "cache", "local-cache", "bin"):
                    (work / directory).mkdir(parents=True)
                sudo = work / "bin/sudo"
                sudo.write_text('#!/bin/sh\nexec "$@"\n')
                sudo.chmod(0o755)
                env = dict(os.environ, PATH=f"{work / 'bin'}:{os.environ['PATH']}")
                harness = f"""
.ONESHELL:
SHELL := /bin/bash
.SHELLFLAGS := -ec
CONFIGURED_ARCH := {arch}
PLATFORM_PATH := {ROOT / 'platform' / platform}
KVERSION := fixture
include {ROOT / 'rules/functions'}
include $(PLATFORM_PATH)/{recipe}
{os.linesep.join(macros)}
SONIC_DPKG_CACHE_METHOD := rwcache
RCACHE_OPTIONS := rwcache
WCACHE_OPTIONS := rwcache
SONIC_DPKG_CACHE_DIR := cache
SONIC_DPKG_LOCAL_CACHE_DIR := local-cache
$(MFT)_BASE_PATH := {work}
$(MFT)_DST_PATH := target/debs
$(MFT)_CACHE_DIR := cache
$(MFT)_CACHE_MODE := GIT_CONTENT_SHA
$(MFT)_DEP_MOD_SHA := fixturedep
$(MFT)_MOD_HASH := fixturesource
.PHONY: metadata save restore
metadata:
\t@printf '%s\\n' '$(MFT_VERSION)-$(MFT_REVISION)' $(MFT) $($(MFT)_DERIVED_DEBS) $($(MFT)_EXTRA_DEBS)
save:
\t: > target/debs/$(MFT).log
\t$(call SAVE_INTO_CACHE,$(MFT),target/debs/$(MFT))
restore:
\t$(call LOAD_FROM_CACHE,$(MFT),target/debs/$(MFT))
"""
                makefile = work / "Makefile"
                makefile.write_text(harness)

                def make(target):
                    return subprocess.run(
                        ["make", "--no-print-directory", "-s", target],
                        cwd=work, env=env, text=True, check=True,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    ).stdout

                version, *registered = make("metadata").splitlines()
                downloaded = {
                    f"{name}_{version}_{arch}.deb"
                    for name in ("mft-autocomplete", "mft-mlx5", "mft-nvredfish")
                }
                outputs = {
                    name: name.encode() for name in set(registered) | downloaded
                }
                for name, payload in outputs.items():
                    (work / "target/debs" / name).write_bytes(payload)
                make("save")
                for name in outputs:
                    (work / "target/debs" / name).unlink()
                make("restore")
                for name, payload in outputs.items():
                    restored = work / "target/debs" / name
                    self.assertTrue(restored.is_file(), f"Cache omitted {name}")
                    self.assertEqual(restored.read_bytes(), payload)
                log = work / "target/debs" / f"{registered[0]}.log"
                self.assertIn("[ CACHE::LOADED ]", log.read_text())


class PlatformOutputPermissionsTest(unittest.TestCase):
    def test_issu_version_permissions_do_not_depend_on_umask(self):
        recipe = ROOT / "platform/mellanox/issu-version/Makefile"
        for mask, existing_mode in ((0o022, None), (0o002, None), (0o002, 0o664)):
            with self.subTest(umask=oct(mask), existing_mode=existing_mode), \
                    tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                sdk = work / "sx_sdk"
                sdk.write_text("#!/bin/sh\nprintf '%s\\n' 'SDK ISSU 42'\n")
                sdk.chmod(0o755)
                output = work / "issu-version"
                if existing_mode is not None:
                    output.write_text("previous version\n")
                    output.chmod(existing_mode)
                env = dict(os.environ, PATH=f"{work}:{os.environ['PATH']}")
                subprocess.run(
                    ["make", "--no-print-directory", "-s", "-B", "-f",
                     str(recipe), f"DEST={work}", str(output)],
                    cwd=work, env=env, umask=mask, check=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                self.assertEqual(output.read_text(), "ISSU 42\n")
                self.assertEqual(output.stat().st_mode & 0o777, 0o644)

    def test_syncd_rdb_cli_permissions_do_not_depend_on_source_mode(self):
        for relative in (
            "platform/mellanox/docker-syncd-mlnx/Dockerfile.j2",
            "platform/broadcom/docker-syncd-brcm/Dockerfile.j2",
            "platform/broadcom/docker-syncd-brcm-dnx/Dockerfile.j2",
            "platform/broadcom/docker-syncd-brcm-legacy-th/Dockerfile.j2",
        ):
            command = next(
                shlex.split(line.removeprefix("RUN "))
                for line in (ROOT / relative).read_text().splitlines()
                if line.startswith("RUN chmod ") and "/usr/bin/rdb-cli" in line
            )
            for mode in (0o644, 0o664):
                with self.subTest(dockerfile=relative, source_mode=oct(mode)), \
                        tempfile.TemporaryDirectory() as tmp:
                    output = Path(tmp) / "rdb-cli"
                    output.write_text("fixture\n")
                    output.chmod(mode)
                    subprocess.run(
                        command[:-1] + [str(output)], check=True,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    )
                    self.assertEqual(output.stat().st_mode & 0o777, 0o755)


if __name__ == "__main__":
    unittest.main()
