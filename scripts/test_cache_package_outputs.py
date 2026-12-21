"""Exercise package-output registration through the real cache save/load macros."""

import os
from pathlib import Path
import shlex
import shutil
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

    def test_bluefield_downloads_keep_their_mode_through_the_cache(self):
        # docker-syncd-bluefield copies these packages into a layer that keeps
        # their mode, so fresh and restored packages must not depend on umask.
        cache = (ROOT / "Makefile.cache").read_text()
        rules = [
            line for line in cache.splitlines()
            if line.startswith(("RCACHE_OPTIONS :=", "WCACHE_OPTIONS :="))
        ]
        for name in (
            "SHOW_WHY", "LOAD_CACHE", "SAVE_CACHE", "LOAD_FROM_CACHE",
            "SAVE_INTO_CACHE", "CHECK_RCACHE_ENABLED", "CHECK_WCACHE_ENABLED",
        ):
            start = cache.index(f"define {name}\n")
            rules.append(cache[start:cache.index("\nendef", start) + len("\nendef")])
        marker = "$(addprefix $(DEBS_PATH)/, $(SONIC_ONLINE_DEBS)) :"
        recipe = marker + (ROOT / "slave.mk").read_text().split(marker, 1)[1].split(
            "\nSONIC_TARGET_LIST +=", 1)[0]
        tools = {
            "wget": "exit 0\n",
            "sudo": 'exec "$@"\n',
            # Like curl, create the output file with the caller's umask.
            "curl": (
                'while [ "$#" -gt 1 ]; do\n'
                '    [ "$1" != -o ] || output=$2\n'
                '    shift\n'
                'done\n'
                'printf "%s\\n" "${output##*/}" > "$output"\n'
                'printf "%s\\n" "${output##*/}" >> "$DOWNLOADS"\n'
            ),
        }
        for producer, consumer in ((0o002, 0o022), (0o022, 0o077)):
            with self.subTest(producer=oct(producer), consumer=oct(consumer)), \
                    tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                debs = work / "target/debs"
                for directory in (debs, work / "cache", work / "bin",
                                  work / "scripts/package_build_shell"):
                    directory.mkdir(parents=True)
                shutil.copy2(ROOT / "scripts/package_build_shell/bash",
                             work / "scripts/package_build_shell/bash")
                (work / ".platform").touch()
                for name, body in tools.items():
                    (work / "bin" / name).write_text("#!/bin/sh\n" + body)
                    (work / "bin" / name).chmod(0o755)
                (work / "Makefile").write_text(f"""
.ONESHELL:
.SECONDEXPANSION:
SHELL := /bin/bash
.SHELLFLAGS := -ec
CONFIGURED_ARCH := arm64
DEBS_PATH := target/debs
PLATFORM_PATH := {ROOT / 'platform/nvidia-bluefield'}
RECIPE_DIR := recipes
include {ROOT / 'rules/functions'}
# The build-log wrappers need a full build tree.
HEADER :=
FOOTER :=
LOG :=
include $(PLATFORM_PATH)/recipes/dpu-sai.mk
include $(PLATFORM_PATH)/recipes/sdk.mk
include $(PLATFORM_PATH)/recipes/sdk.dep
include $(PLATFORM_PATH)/recipes/dpu-sai.dep
{os.linesep.join(rules)}
SONIC_DPKG_CACHE_METHOD := rwcache
SONIC_DPKG_CACHE_DIR := cache
SONIC_DPKG_LOCAL_CACHE_DIR := cache
$(foreach deb,$(SONIC_ONLINE_DEBS),$(eval $(deb)_DST_PATH := $(DEBS_PATH)) \\
	$(eval $(deb)_BASE_PATH := $(CURDIR))$(eval $(deb)_CACHE_DIR := cache) \\
	$(eval $(deb)_DEP_MOD_SHA := fixturedep)$(eval $(deb)_MOD_HASH := fixturesource))
.PHONY: list online
list:
\t@printf '%s\\n' $(sort $(foreach deb,$(SONIC_ONLINE_DEBS),$(deb) $($(deb)_DERIVED_DEBS)))
online: $(addprefix $(DEBS_PATH)/,$(SONIC_ONLINE_DEBS))
{recipe}
""")

                def make(target, mask):
                    downloads = work / "downloads"
                    downloads.write_text("")
                    result = subprocess.run(
                        ["make", "--no-print-directory", "-s", target,
                         f"SDK_VERSIONS_FILE={work / 'VERSIONS'}"],
                        cwd=work, umask=mask, text=True,
                        env=dict(os.environ, DOWNLOADS=str(downloads),
                                 PATH=f"{work / 'bin'}:{os.environ['PATH']}"),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr[-3000:])
                    return result.stdout, set(downloads.read_text().split())

                expected = set(make("list", producer)[0].split())

                def packages():
                    found = {path.name: path for path in debs.glob("*.deb")}
                    self.assertEqual(set(found), expected)
                    for name, path in found.items():
                        self.assertEqual(path.read_text(), name + "\n")
                        self.assertEqual(path.stat().st_mode & 0o777, 0o644, name)
                    return found.values()

                self.assertEqual(make("online", producer)[1], expected)
                for path in packages():
                    path.unlink()
                restored = expected - make("online", consumer)[1]
                packages()
                # Dependents' cache keys include these packages' own keys.
                for prefix in ("mlnx-sai_", "mlnx-sai-dbgsym_",
                               "mlnx-ofed-kernel-dkms_", "mlnx-dpdk-dev_"):
                    self.assertTrue(any(name.startswith(prefix) for name in restored),
                                    prefix)


class PlatformModuleSelectionTest(unittest.TestCase):
    def test_bluefield_drivers_override_same_named_in_tree_modules(self):
        search = os.pathsep.join((os.environ["PATH"], "/usr/sbin", "/sbin"))
        tools = {
            name: shutil.which(name, path=search)
            for name in ("gcc", "depmod", "dh_installdirs")
        }
        missing = sorted(name for name, path in tools.items() if not path)
        if missing:
            self.skipTest("missing " + ", ".join(missing))
        kversion = "6.12.0-fixture"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            package = work / "package"
            shutil.copytree(
                ROOT / "platform/nvidia-bluefield/bluefield-platform-modules/debian",
                package / "debian",
            )
            drivers = package / "drivers"
            drivers.mkdir()
            for name in ("sdhci-of-dwcmshc", "mlxbf-bootctl"):
                modinfo = name.replace("-", "_")
                subprocess.run(
                    [tools["gcc"], "-c", "-x", "c", "-", "-o",
                     str(drivers / f"{name}.ko")],
                    input='__attribute__((section(".modinfo"), used)) static '
                          f'const char name[] = "name={modinfo}";\n',
                    text=True, check=True, capture_output=True,
                )
            subprocess.run(
                ["make", "-s", "-f", "debian/rules", "override_dh_auto_install",
                 f"KVERSION={kversion}"],
                cwd=package, env=dict(os.environ, DEB_HOST_ARCH="arm64"),
                text=True, check=True, capture_output=True,
            )
            installed = package / "debian/bluefield-platform-modules"
            # depmod keeps the first equal-priority module in directory order.
            for platform_first in (False, True):
                with self.subTest(platform_first=platform_first):
                    root = work / f"root-{platform_first}"
                    modules = root / "lib/modules" / kversion
                    in_tree = modules / "kernel/drivers/mmc/host"

                    def install_in_tree():
                        in_tree.mkdir(parents=True)
                        shutil.copy(drivers / "sdhci-of-dwcmshc.ko", in_tree)

                    def install_platform():
                        shutil.copytree(
                            installed / "lib/modules" / kversion / "extra",
                            modules / "extra",
                        )

                    order = (install_in_tree, install_platform)
                    for install in (order[::-1] if platform_first else order):
                        install()
                    subprocess.run(
                        [tools["depmod"], "-b", str(root),
                         "-C", str(installed / "lib/depmod.d"), kversion],
                        text=True, check=True, capture_output=True,
                    )
                    self.assertIn(
                        "extra/sdhci-of-dwcmshc.ko:",
                        (modules / "modules.dep").read_text().splitlines(),
                    )


if __name__ == "__main__":
    unittest.main()
