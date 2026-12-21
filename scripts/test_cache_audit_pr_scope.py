"""Regression coverage for what the cache audit's PR gate blames on a PR."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
from textwrap import dedent
import unittest


ROOT = Path(__file__).resolve().parents[1]
AUDIT = (ROOT / "scripts/audit_dep_completeness.sh").read_text(encoding="utf-8")


def diff(*files):
    """A `git diff --unified=0` of (path, removed lines, added lines) files."""
    out = []
    for path, removed, added in files:
        out += [
            f"diff --git a/{path} b/{path}",
            "index 0000000..1111111 100644",
            f"--- a/{path}",
            f"+++ b/{path}",
            "@@ -1 +1 @@",
        ]
        out += ["-" + line for line in removed]
        out += ["+" + line for line in added]
    return "\n".join(out) + "\n"


class DiffVarsTest(unittest.TestCase):
    """The variables a PR touches, which Check 10 escalates to P0."""

    def touched(self, text):
        program = AUDIT.split("DIFF_VARS_PY='", 1)[1].split("\n'\n", 1)[0]
        result = subprocess.run(
            [sys.executable, "-c", program], input=text,
            text=True, encoding="utf-8",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return set(result.stdout.split())

    def test_rewritten_line_keeping_a_reference_touches_it(self):
        self.assertEqual(self.touched(diff(("slave.mk",
            ['run = V="$(SONIC_IMAGE_VERSION)" ./a.py'],
            ['run = V="$(SONIC_IMAGE_VERSION)" ./a.py --strict'],
        ))), {"SONIC_IMAGE_VERSION"})

    def test_reference_dropped_from_a_cache_key_touches_it(self):
        self.assertEqual(self.touched(diff(("Makefile.cache",
            ["SONIC_COMMON_FLAGS_LIST := $(CONFIGURED_ARCH) $(FOO)"],
            ["SONIC_COMMON_FLAGS_LIST := $(CONFIGURED_ARCH)"],
        ))), {"CONFIGURED_ARCH", "FOO"})

    def test_reference_moved_within_a_file_touches_it(self):
        self.assertEqual(self.touched(diff(("slave.mk",
            ["\tINSTALLER_ONLY=$(FOO) ./build_image.sh"],
            ["\tFOO=$(FOO) dpkg-buildpackage -b"],
        ))), {"FOO"})

    def test_new_reference_touches_it(self):
        self.assertEqual(self.touched(diff(("slave.mk",
            ["\tcp a b"],
            ['\tcp a b DEST="$(IMAGE_DISTRO_DEBS_PATH)"'],
        ))), {"IMAGE_DISTRO_DEBS_PATH"})

    def test_reference_moved_to_another_file_touches_it(self):
        self.assertEqual(self.touched(diff(
            ("slave.mk", ["X = $(FOO)"], []),
            ("rules/foo.mk", [], ["FOO_BUILD_ENV += $(FOO)"]),
        )), {"FOO"})

    def test_added_or_removed_export_touches_it(self):
        self.assertEqual(self.touched(diff(("slave.mk",
            ["export OLD_FLAG"],
            ["export NEW_FLAG", "export A=1 B=$(C)"],
        ))), {"OLD_FLAG", "NEW_FLAG", "A", "B", "C"})

    def test_removed_line_starting_with_dashes_is_content(self):
        self.assertEqual(self.touched(diff(("slave.mk",
            [], ["-- $(FOO)"],
        )) + diff(("Makefile", ["-- $(BAR)"], ["++ $(BAR) $(BAR)"]))),
            {"FOO", "BAR"})


class PackageEnableGuardTest(unittest.TestCase):
    def test_flag_only_enables_package(self):
        declaration = dedent("""\
            EXAMPLE = example_1.0_$(CONFIGURED_ARCH).deb
            $(EXAMPLE)_SRC_PATH = $(SRC_PATH)/example
            $(EXAMPLE)_DEPENDS = $(LIBEXAMPLE_DEV)
            SONIC_DPKG_DEBS += $(EXAMPLE)
            EXAMPLE_DBG = example-dbg_1.0_$(CONFIGURED_ARCH).deb
            $(EXAMPLE_DBG)_DEPENDS += $(EXAMPLE)
            $(eval $(call add_derived_package,$(EXAMPLE),$(EXAMPLE_DBG)))
            """)
        guard = "ifeq ($(INCLUDE_EXAMPLE), y)\n"
        dependency = "$(EXAMPLE)_DEPENDS += $(LIBOPTIONAL_DEV)\n"
        cases = {
            "complete declaration under a single guard": (guard + declaration + "endif\n", 0),
            "dependency of an existing package": (declaration + guard + dependency + "endif\n", 1),
            "alternative branch": (guard + declaration + "else\n" + declaration + "endif\n", 1),
            "nested guard": (guard + declaration + guard + dependency + "endif\nendif\n", 1),
            "another package": (guard + declaration + "$(OTHER)_DEPENDS += $(LIBEXAMPLE_DEV)\nendif\n", 1),
            "continued assignment": (
                guard + declaration + "$(EXAMPLE)_DEPENDS += \\\n    $(LIBOPTIONAL_DEV)\nendif\n",
                1,
            ),
        }

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recipe = root / "example.mk"
            dep = root / "example.dep"
            dep.write_text("$(EXAMPLE)_DEP_FLAGS := $(SONIC_COMMON_FLAGS_LIST)\n", encoding="utf-8")
            probe = root / "probe.sh"
            audit = AUDIT.rsplit('\nmain "$@"', 1)[0]
            probe.write_text(
                audit + '\nflag_only_enables_package INCLUDE_EXAMPLE example.mk example.dep\n',
                encoding="utf-8",
            )
            for name, (contents, expected) in cases.items():
                with self.subTest(name=name):
                    recipe.write_text(contents, encoding="utf-8")
                    result = subprocess.run(
                        [os.environ.get("BASH", "bash"), str(probe)],
                        cwd=root, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, expected, result.stderr)


class RecipeInvokedScriptsTest(unittest.TestCase):
    """Check 28: scripts a slave.mk recipe runs that no cache key hashes."""

    def findings(self, scripts):
        function = AUDIT.split("check_recipe_invoked_scripts() {", 1)[1]
        function = "check_recipe_invoked_scripts() {" + function.split("\n}\n", 1)[0] + "\n}\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts").mkdir()
            for script in scripts:
                (root / script).write_text("", encoding="utf-8")
            (root / "Makefile.cache").write_text("", encoding="utf-8")
            (root / "slave.mk").write_text(
                "".join(f"\t./{script}\n" for script in scripts),
                encoding="utf-8", newline="\n",
            )
            harness = """
REPO_ROOT=$(pwd)
MAKEFILE_CACHE="$REPO_ROOT/Makefile.cache"
add_finding() { printf 'FINDING:%s:%s\\n' "$1" "$2"; }
"""
            result = subprocess.run(
                [os.environ.get("BASH", "bash")],
                input=harness + function + "\ncheck_recipe_invoked_scripts\ntrue\n",
                cwd=root, text=True, encoding="utf-8",
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return {line for line in result.stdout.splitlines() if line.startswith("FINDING:")}

    def test_sbom_scripts_are_not_reported(self):
        self.assertEqual(self.findings([
            "scripts/build_sbom.sh", "scripts/build_sbom.py",
            "scripts/install_sbom_tool.sh", "scripts/sbom_fragment.py",
            "scripts/sbom_cve_refs.py", "scripts/sbom_purl.py",
            "scripts/sbom_parse_lockfiles.py",
            "scripts/sbom_extract_vex_from_patches.py",
            "scripts/wait_for_docker.sh",
        ]), set())

    def test_other_unhashed_scripts_are_still_reported(self):
        self.assertEqual(
            self.findings(["scripts/prepare_docker_buildinfo.sh", "scripts/sbom_purl.py"]),
            {"FINDING:P2:scripts/prepare_docker_buildinfo.sh"},
        )


class DepFilesAliasingTest(unittest.TestCase):
    """Check 15a: a package's DEP_FILES hashing another package's source."""

    def test_package_is_paired_with_the_spath_its_dep_files_came_from(self):
        def source_function(name):
            body = AUDIT.split(f"\n{name}() {{", 1)[1].split("\n}\n", 1)[0]
            return f"{name}() {{{body}\n}}\n"

        def section(package, reset_spath=True, rebuild=True):
            lines = []
            if reset_spath:
                lines.append(f"SPATH := $($({package})_SRC_PATH)")
            if rebuild:
                lines += [
                    "DEP_FILES := $(SONIC_COMMON_FILES_LIST)",
                    "DEP_FILES += $(shell git ls-files -- $(SPATH))",
                ]
            return lines + [f"$({package})_DEP_FILES := $(DEP_FILES)", ""]

        def submodule_section(package, reset_spath=True):
            lines = []
            if reset_spath:
                lines += [
                    f"SPATH := $($({package})_SRC_PATH)",
                    "DEP_FILES := $(SONIC_COMMON_FILES_LIST)",
                    "SMDEP_FILES := $(addprefix $(SPATH)/,"
                    "$(shell cd $(SPATH) && git ls-files))",
                ]
            return lines + [
                f"$({package})_DEP_FILES := $(DEP_FILES)",
                f"$({package})_SMDEP_FILES := $(SMDEP_FILES)",
                "",
            ]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "example.mk").write_text("".join(
                f"$({package})_SRC_PATH = $(SRC_PATH)/{package.lower()}\n"
                for package in ("A", "B", "C", "D", "E", "F")
            ), encoding="utf-8")
            (root / "example.dep").write_text("\n".join(
                section("A")
                + section("B", rebuild=False)
                + section("C")
                + section("D", reset_spath=False, rebuild=False)
                + submodule_section("E")
                + submodule_section("F", reset_spath=False)
            ), encoding="utf-8")
            harness = """
REPO_ROOT=$(pwd)
FILTER_PACKAGE=
all_dep_files() { echo "$REPO_ROOT/example.dep"; }
is_package_dep() { true; }
pkg_label() { echo example; }
add_finding() { printf 'FINDING:%s\\n' "$3"; }
"""
            result = subprocess.run(
                [os.environ.get("BASH", "bash")],
                input=harness + source_function("pkg_var_src_dir")
                + source_function("check_dep_files_structural")
                + "\ncheck_dep_files_structural\n",
                cwd=root, text=True, encoding="utf-8",
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            {line.split(" (", 1)[0] for line in result.stdout.splitlines()
             if line.startswith("FINDING:DEP_FILES aliasing")},
            {
                "FINDING:DEP_FILES aliasing — $(B)_DEP_FILES reuses SPATH from $(A)_SRC_PATH",
                "FINDING:DEP_FILES aliasing — $(D)_DEP_FILES reuses SPATH from $(C)_SRC_PATH",
                "FINDING:DEP_FILES aliasing — $(F)_SMDEP_FILES reuses SPATH from $(E)_SRC_PATH",
            },
        )


if __name__ == "__main__":
    unittest.main()
