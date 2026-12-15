"""Check the runtime, debug, and disabled ICCPD selections in the real Make rule."""

from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[3]


class IccpdMakeTest(unittest.TestCase):
    def evaluate(self, **changes):
        values = dict(
            BLDENV="trixie",
            CONFIGURED_ARCH="amd64",
            CONFIGURED_PLATFORM="vs",
            INCLUDE_FIPS="y",
            INCLUDE_ICCPD="y",
            DBG_IMAGE_MARK="dbg",
            BUILD_WITH_BAZEL_WHEN_AVAILABLE="y",
            DOCKERS_PATH="dockers",
            TARGET_PATH="target",
            ICCPD="iccpd_0.0.5_amd64.deb",
            ICCPD_DBG="iccpd-dbg_0.0.5_amd64.deb",
            DOCKER_SWSS_LAYER_TRIXIE="docker-swss-layer-trixie.gz",
        )
        values.update(changes)
        variables = [
            "SONIC_BAZEL_DOCKER_IMAGES",
            "SONIC_BAZEL_DBG_DOCKER_IMAGES",
            "SONIC_BAZEL_SWITCHABLE_IMAGES",
            "docker-iccpd.gz_BAZEL_TARGET",
            "docker-iccpd-$(DBG_IMAGE_MARK).gz_BAZEL_TARGET",
            "docker-iccpd-$(DBG_IMAGE_MARK).gz_BAZEL_DEPENDS",
            "docker-iccpd.gz_DEPENDS",
            "docker-iccpd.gz_LOAD_DOCKERS",
            "docker-iccpd.gz_BASE_IMAGE_FILES",
            "docker-iccpd.gz_RUN_OPT",
            "SONIC_DOCKER_IMAGES",
            "SONIC_INSTALL_DOCKER_IMAGES",
            "SONIC_DOCKER_DBG_IMAGES",
            "SONIC_INSTALL_DOCKER_DBG_IMAGES",
            "docker-iccpd-dbg.gz_PATH",
        ]
        recipe = "include rules/docker-iccpd.mk\n.PHONY: result\nresult:\n\t@printf '%s\\n' "
        recipe += " ".join("'$(" + variable + ")'" for variable in variables) + "\n"
        return subprocess.check_output(
            [
                "make",
                "--no-print-directory",
                "-f",
                "-",
                "result",
                *[key + "=" + value for key, value in values.items()],
            ],
            input=recipe,
            cwd=ROOT,
            text=True,
        ).splitlines()

    def test_selected_runtime_and_debug_use_only_manifest_prerequisites(self):
        result = self.evaluate(SONIC_IMAGE_VERSION="202705.42")
        self.assertEqual(result[:2], ["docker-iccpd.gz", "docker-iccpd-dbg.gz"])
        self.assertEqual(set(result[2].split()), set(result[:2]))
        self.assertEqual(
            result[3:5],
            [
                "//dockers/docker-iccpd:docker-iccpd.gz",
                "//dockers/docker-iccpd:docker-iccpd-dbg.gz",
            ],
        )
        self.assertEqual(
            set(result[5].split()),
            {
                "target/bazel-manifests/" + name + "/manifest.json"
                for name in (
                    "docker-base-trixie",
                    "docker-config-engine-trixie",
                    "docker-swss-layer-trixie",
                    "docker-iccpd",
                    "docker-iccpd-dbg",
                )
            },
        )
        self.assertEqual(result[6].split(), ["iccpd_0.0.5_amd64.deb"])
        self.assertEqual(result[7], "docker-swss-layer-trixie.gz")
        self.assertEqual(result[8], "mclagdctl:/usr/bin/mclagdctl")
        self.assertIn("--cap-add=NET_ADMIN", result[9])
        self.assertIn("-v /etc/sonic:/etc/sonic:ro", result[9])
        self.assertEqual(result[10:14], ["docker-iccpd.gz", "docker-iccpd.gz", "docker-iccpd-dbg.gz", "docker-iccpd-dbg.gz"])
        self.assertEqual(result[14], "dockers/docker-iccpd")

    def test_excluded_profiles_keep_legacy_inputs_and_service_selection(self):
        for settings in (
            {"BLDENV": "bookworm"},
            {"CONFIGURED_ARCH": "arm64"},
            {"CONFIGURED_ARCH": "armhf"},
            {"CONFIGURED_PLATFORM": "broadcom"},
            {"BUILD_WITH_BAZEL_WHEN_AVAILABLE": "n"},
            {"INCLUDE_FIPS": "n"},
            {"DBG_IMAGE_MARK": "debug"},
            {"ENABLE_ASAN": "y"},
            {"CROSS_BUILD_ENVIRON": "y"},
            {"MULTIARCH_QEMU_ENVIRON": "y"},
        ):
            with self.subTest(settings=settings):
                result = self.evaluate(**settings)
                self.assertEqual(result[:2], ["", ""])
                self.assertEqual(result[3:6], ["", "", ""])
                self.assertEqual(result[6].split(), ["iccpd_0.0.5_amd64.deb"])
                self.assertEqual(result[8], "mclagdctl:/usr/bin/mclagdctl")
                if settings.get("BLDENV", "trixie") == "trixie":
                    self.assertIn("docker-iccpd.gz", result[2])

    def test_disabled_include_flag_skips_bazel_and_installer_membership(self):
        result = self.evaluate(INCLUDE_ICCPD="n")
        self.assertEqual(result[:6], ["", "", "", "", "", ""])
        self.assertEqual(result[10:14], ["", "", "", ""])


if __name__ == "__main__":
    unittest.main()
