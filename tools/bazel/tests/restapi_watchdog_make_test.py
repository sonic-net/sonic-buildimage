"""Check the runtime and debug RESTAPI watchdog selections in the real Make rule."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VARIABLES = (
    "SONIC_BAZEL_DOCKER_IMAGES",
    "SONIC_BAZEL_DBG_DOCKER_IMAGES",
    "SONIC_INSTALL_DOCKER_IMAGES",
    "SONIC_INSTALL_DOCKER_DBG_IMAGES",
    "docker-restapi-watchdog.gz_BAZEL_TARGET",
    "docker-restapi-watchdog-dbg.gz_BAZEL_TARGET",
)


def select(**overrides):
    options = dict(
        BLDENV="trixie",
        CONFIGURED_PLATFORM="vs",
        CONFIGURED_ARCH="amd64",
        INCLUDE_FIPS="y",
        DBG_IMAGE_MARK="dbg",
        BUILD_WITH_BAZEL_WHEN_AVAILABLE="y",
        INCLUDE_RESTAPI="y",
    )
    options.update(overrides)
    recipe = "include rules/docker-restapi-watchdog.mk\nshow:\n\t@printf '%s\\n' "
    recipe += " ".join("'$(" + name + ")'" for name in VARIABLES) + "\n"
    process = subprocess.run(
        ["make", "-sf", "-", "show", *[f"{k}={v}" for k, v in options.items()]],
        input=recipe,
        text=True,
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    return process.stdout.splitlines()


class RestapiWatchdogMakeTest(unittest.TestCase):
    def test_native_installer_and_archive_targets(self):
        runtime, debug = "docker-restapi-watchdog.gz", "docker-restapi-watchdog-dbg.gz"
        self.assertEqual(
            select(),
            [
                runtime,
                debug,
                runtime,
                debug,
                "//dockers/docker-restapi-watchdog:" + runtime,
                "//dockers/docker-restapi-watchdog:" + debug,
            ],
        )

    def test_disabled_install_still_allows_direct_bazel_build(self):
        runtime, debug = "docker-restapi-watchdog.gz", "docker-restapi-watchdog-dbg.gz"
        self.assertEqual(
            select(INCLUDE_RESTAPI="n"),
            [
                runtime,
                debug,
                "",
                "",
                "//dockers/docker-restapi-watchdog:" + runtime,
                "//dockers/docker-restapi-watchdog:" + debug,
            ],
        )

    def test_legacy_profiles(self):
        for key, value in (
            ("BUILD_WITH_BAZEL_WHEN_AVAILABLE", "n"),
            ("ENABLE_ASAN", "y"),
            ("CONFIGURED_ARCH", "arm64"),
            ("CONFIGURED_PLATFORM", "broadcom"),
            ("BLDENV", "bookworm"),
            ("INCLUDE_FIPS", "n"),
            ("CROSS_BUILD_ENVIRON", "y"),
            ("MULTIARCH_QEMU_ENVIRON", "y"),
        ):
            with self.subTest(key=key):
                self.assertEqual(
                    select(**{key: value})[:4],
                    ["", "", "docker-restapi-watchdog.gz", "docker-restapi-watchdog-dbg.gz"],
                )


if __name__ == "__main__":
    unittest.main()
