"""Finite HFT validation contracts: no image builds, Docker, or live services."""

from contextlib import nullcontext
import copy
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools.bazel.ci import vs_container_probe as probe
from tools.bazel.ci import vs_probe_policy as policy
from tools.bazel.ci import vs_standalone_probes as standalone
from tools.bazel.ci import vs_validation_bundles as bundles
from tools.bazel.tests.hft_make_test import ROOT, select

HFT = "docker-hft"
OWNER = ROOT / "dockers/docker-hft"
SPEC = importlib.util.spec_from_file_location("hft_runtime_probe", OWNER / "bazel/runtime_probe.py")
runtime = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runtime)
NATIVE = {"kind": "file", "sha256": "owner", "mode": 0o755, "uid": 0, "gid": 0,
          "build_id": "aabb", "has_debuglink": True, "needed": ["libc.so.6"], "elf_machine": 62}
SETTINGS = {"Entrypoint": ["/usr/bin/docker_init.sh"], "Env": ["DEBIAN_FRONTEND=noninteractive"]}


def bundle(debug):
    archives = {"runtime": {"file": HFT + ".gz", "sha256": "runtime"}}
    if debug:
        archives["debug"] = {"file": HFT + "-dbg.gz", "sha256": "debug"}
    return {"image": HFT, "architecture": "amd64", "revision": "test", "build_version": "test",
            "archives": archives, "debug_enabled": debug, "supports_debug": True}


def report(selected):
    native = {"usr/bin/countersyncd": NATIVE}
    return {"images": {row["file"].removesuffix(".gz"): {"native": native}
                       for row in selected["archives"].values()}, "runtime_native": native}


class HftValidationTest(unittest.TestCase):
    def test_make_selection_reaches_matrix_upload_and_registered_probe(self):
        self.assertRegex((ROOT / "rules/config").read_text(), r"(?m)^INCLUDE_HFT\s*=\s*y\s*$")
        selected = select()
        for debug in (False, True):
            with self.subTest(debug=debug), tempfile.TemporaryDirectory() as temporary:
                archives = {selected[0]: selected[6]}
                if debug:
                    archives[selected[1]] = selected[7]
                families = bundles.validation_targets(archives, [selected[1]], debug)
                self.assertEqual(set(families[HFT]["members"]), {"runtime", "debug"} if debug else {"runtime"})
                self.assertEqual(bundles.PARENT_IMAGES[HFT], bundles.SWSS)
                directory = Path(temporary)
                (directory / "selection.json").write_text(json.dumps({
                    "installer_archives": list(archives), "registered_debug": [selected[1]],
                    "validation_only_debug": [], "debug_enabled": debug,
                }))
                for image, family in families.items():
                    (directory / image).mkdir()
                    (directory / image / "bundle.json").write_text(json.dumps({"archives": family["members"]}))
                matrix = bundles.matrix(directory, "y" if debug else "n")
                self.assertIn({"image": HFT}, matrix["include"])
                self.assertIn(HFT, standalone.STANDALONE_IMAGES)
                self.assertNotIn(HFT, policy.FAMILIES)  # Standalone dispatch must not fall through to *_loaded.py.
                text = (ROOT / ".github/workflows/bazel-oci.yml").read_text()
                step = text.split("      - name: Publish docker-hft for validation\n", 1)[1].split("\n      - ", 1)[0]
                self.assertIn("if: contains(fromJSON(steps.bundles.outputs.matrix).include.*.image, 'docker-hft')", step)
                self.assertIn("uses: actions/upload-artifact@", step)
                self.assertIn("name: ${{ steps.bundles.outputs.prefix }}-docker-hft", step)
                self.assertIn("path: vs-${{ github.run_id }}-${{ github.run_attempt }}/artifacts/vs/containers/docker-hft/", step)
                self.assertIn("if-no-files-found: error", step)
                self.assertIn("name: ${{ needs.vs_container.outputs.artifact_prefix }}-${{ matrix.image }}", text)
                (directory / HFT / "bundle.json").unlink()
                with self.assertRaises(FileNotFoundError):
                    bundles.matrix(directory, "y" if debug else "n")
        disabled = select(INCLUDE_HFT="n")
        self.assertEqual(disabled[:4], [""] * 4)
        self.assertNotIn(HFT, bundles.validation_targets({}, [], False))
        containers = json.loads((ROOT / "tools/bazel/image/vs/metadata/containers.json").read_text())
        self.assertFalse(containers["containers"][HFT]["installed"])

    def test_startup_registry_rejects_broken_hft_defaults(self):
        common = standalone.vs_container_validation
        common.verify_startup(HFT, SETTINGS)
        common.verify_startup(HFT, {**SETTINGS, "Cmd": []})
        for change in ({"Entrypoint": ["/bin/true"]}, {"Cmd": ["--version"]},
                       {"Env": []}, {"ExposedPorts": {"123/tcp": {}}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                common.verify_startup(HFT, {**SETTINGS, **change})

    def test_selected_owner_targets_and_projected_fixtures(self):
        for debug in (False, True):
            targets = policy.preparation_targets(HFT, debug)
            self.assertEqual(targets["service.files.tar"], "//dockers/docker-hft:files")
            self.assertEqual(targets["source-runtime.tar"], "//dockers/docker-swss-layer-trixie:source_runtime")
            self.assertEqual("all-debug.tar" in targets, debug)
            self.assertEqual("openssh.source.tar" in targets, debug)
            self.assertEqual("hft-debug.status" in targets, debug)
            self.assertEqual("hft-debug.packages.json" in targets, debug)
        targets = policy.preparation_targets(HFT, True)
        self.assertEqual(targets["all-debug.tar"], "//dockers/docker-hft:all_debug_symbols")
        self.assertEqual(targets["debug-accounts.tar"], "//dockers/docker-hft:debug_accounts")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            sources = {}
            for name in targets:
                path = sources[name] = directory / name
                if name.endswith(".tar"):
                    with tarfile.open(path, "w") as archive:
                        item = tarfile.TarInfo("usr/share/fixture/" + name)
                        item.size, item.mode = 1, 0o644
                        archive.addfile(item, io.BytesIO(b"x"))
                else:
                    path.write_text("{}")
            # No compiler/readelf invocation: these are independent owner-metadata fixtures.
            with patch.object(policy, "source_members", return_value={"usr/bin/countersyncd": NATIVE}):
                for variant in ("runtime", "debug"):
                    products = policy.prepare(HFT, "test", variant, None, sources, directory)
                    owners = json.loads(products[variant + ".owners.json"].read_text())
                    self.assertIn("usr/bin/countersyncd", owners["native"])
                    self.assertIn("service.files.tar", owners["owners"])
                    self.assertEqual("all-debug.tar" in owners["owners"], variant == "debug")
                    self.assertEqual("openssh.source.tar" in owners["owners"], variant == "debug")
                    staged = bundles.stage_probe_fixtures(HFT, products, directory)
                    self.assertIn(variant + ".owners.json", staged)
                    self.assertFalse(any(name.endswith(".tar") for name in staged))
                    self.assertIn("hft-debug.packages.json", staged)

    def test_main_dispatches_selected_variants_to_the_installed_hft_probe(self):
        for debug in (False, True):
            with self.subTest(debug=debug), tempfile.TemporaryDirectory() as temporary:
                selected = bundle(debug)
                args = ["probe", "--artifacts", temporary, "--image", HFT, "--revision", "test",
                        "--debug-layer", "y" if debug else "n", "--build-version", "test"]
                with patch("sys.argv", args), \
                        patch.object(probe.common, "validate_artifacts", return_value=selected), \
                        patch.object(probe, "runtime_report", return_value=report(selected)), \
                        patch.object(standalone, "verify_full_parent") as parent, \
                        patch.object(standalone.vs_container_validation, "loaded_image", side_effect=lambda *a: nullcontext("hft:test")), \
                        patch.object(standalone.vs_container_validation, "read_oci", return_value={"config": {"config": SETTINGS}}), \
                        patch.object(standalone, "run", return_value=json.dumps({"status": "passed", "scope": "installed-cli"})) as run, \
                        patch.object(probe.subprocess, "run", side_effect=AssertionError("unexpected external execution")):
                    probe.main()
                self.assertEqual(run.call_count, 2 if debug else 1)
                self.assertEqual(parent.call_count, run.call_count)
                for call in run.call_args_list:
                    self.assertEqual(call.args, ("hft:test", "/usr/bin/python3", ["-B", "/probe/check.py"]))
                    self.assertIn(str(OWNER / "bazel/runtime_probe.py"), " ".join(call.kwargs["options"]))
                result = json.loads((Path(temporary) / "vs-validation.json").read_text())
                self.assertEqual(result["status"], "passed")
                for spec in selected["archives"].values():
                    self.assertTrue((Path(temporary) / (spec["file"].removesuffix(".gz") + ".runtime.json")).is_file())

    def test_missing_native_wrong_entrypoint_or_failed_probe_cannot_pass(self):
        for failure in ("owner", "entrypoint", "probe"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                selected = bundle(False)
                evidence = report(selected)
                settings = copy.deepcopy(SETTINGS)
                if failure == "owner":
                    evidence["images"][HFT]["native"] = {}
                elif failure == "entrypoint":
                    settings["Entrypoint"] = ["/bin/true"]
                with patch.object(standalone, "verify_full_parent"), \
                        patch.object(standalone.vs_container_validation, "loaded_image", return_value=nullcontext("hft:test")), \
                        patch.object(standalone.vs_container_validation, "read_oci", return_value={"config": {"config": settings}}), \
                        patch.object(standalone, "run", return_value='{"status":"failed","scope":"installed-cli"}') as run:
                    with self.assertRaisesRegex(ValueError, "source owner|entrypoint differs|CLI probe did not pass"):
                        standalone.standalone(HFT, Path(temporary), selected, evidence)
                self.assertEqual(run.call_count, int(failure == "probe"))
                self.assertFalse((Path(temporary) / (HFT + ".runtime.json")).exists())

    def test_parent_and_native_payload_mutations_fail(self):
        path = "usr/bin/countersyncd"
        native = {path: NATIVE}
        evidence = {"native": native, "owners": {}}
        selected = {"image": HFT, "fixtures": {}}
        probe.native_expectations(Path("."), selected, "runtime", native, evidence)
        changed = copy.deepcopy(native)
        changed[path]["sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "source owner ELF"):
            probe.native_expectations(Path("."), selected, "runtime", changed, evidence)
        with self.assertRaisesRegex(ValueError, "matching detached symbols"):
            probe.native_expectations(Path("."), selected, "debug", native, evidence)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "parent.json").write_text(json.dumps({"image": bundles.SWSS}))
            for variant in ("runtime", "debug"):
                (directory / (variant + ".owners.json")).write_text(json.dumps({"owners": {
                    "service.files.tar": {}, "debug-tools.tar": {}, "debug-accounts.tar": {},
                }}))
                parent = {"config": {"rootfs": {"diff_ids": ["parent"]}}, "files": native}
                current = copy.deepcopy(parent)
                with patch.object(standalone.vs_container_validation, "read_oci", side_effect=lambda d, v: parent if v == "parent" else current), \
                        patch.object(standalone.base_images, "verify_directory_aliases"):
                    standalone.verify_full_parent(directory, {"image": HFT}, variant, "unused")
                    current["files"][path]["sha256"] = "changed"
                    with self.assertRaisesRegex(ValueError, "changed inherited payload"):
                        standalone.verify_full_parent(directory, {"image": HFT}, variant, "unused")
                    current["config"]["rootfs"]["diff_ids"] = ["unrelated"]
                    with self.assertRaisesRegex(ValueError, "inherit the selected parent's layers"):
                        standalone.verify_full_parent(directory, {"image": HFT}, variant, "unused")

    def test_runtime_only_rejects_each_hft_debug_policy_path(self):
        required = json.loads((OWNER / "debug_source_paths.json").read_bytes())["packages"]["openssh-client"]["required_paths"]
        self.assertTrue(required)
        symbols = "usr/lib/debug/.build-id/aa/bb.debug"
        native = {"usr/bin/countersyncd": NATIVE}
        # No debug owner inventory exists when the companion is disabled.
        for source_native in (native, {}):
            probe.verify_debug_separation(HFT, "runtime", source_native, {}, set(native))
            for path in required:
                with self.subTest(path=path, native=bool(source_native)):
                    with self.assertRaisesRegex(ValueError, "runtime contains debug-only files") as error:
                        probe.verify_debug_separation(HFT, "runtime", source_native, {}, {*native, path})
                    self.assertIn(path, str(error.exception))
        with self.assertRaisesRegex(ValueError, "runtime contains debug-only files"):
            probe.verify_debug_separation(HFT, "runtime", native, {}, {*native, symbols})

    def test_runtime_only_reads_the_owner_policy_instead_of_fixed_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            policy_file = root / "dockers/docker-hft/debug_source_paths.json"
            policy_file.parent.mkdir(parents=True)
            declared = "usr/libexec/hft-debug-only-fixture"
            policy_file.write_text(json.dumps({"packages": {"openssh-client": {"required_paths": [declared]}}}))
            with patch.object(probe, "ROOT", root):
                probe.verify_debug_separation(HFT, "runtime", {}, {}, {"usr/bin/countersyncd"})
                with self.assertRaisesRegex(ValueError, declared):
                    probe.verify_debug_separation(HFT, "runtime", {}, {}, {declared})
                policy_file.unlink()
                with self.assertRaises(FileNotFoundError):
                    probe.verify_debug_separation(HFT, "runtime", {}, {}, set())

    def test_paired_debug_keeps_complete_owner_inventory_checks(self):
        required = json.loads((OWNER / "debug_source_paths.json").read_bytes())["packages"]["openssh-client"]["required_paths"]
        symbols = "usr/lib/debug/.build-id/aa/bb.debug"
        extra_owner_path = "usr/libexec/openssh-owner-fixture"
        owners = {"all-debug.tar": {symbols: {}}, "openssh.source.tar": [*required, extra_owner_path]}
        native = {"usr/bin/countersyncd": NATIVE}
        # Paired mode must continue using the complete selected owner inventory,
        # not replace it with the runtime-only required-path subset.
        with tempfile.TemporaryDirectory() as temporary, patch.object(probe, "ROOT", Path(temporary)):
            probe.verify_debug_separation(HFT, "debug", native, owners, set(native))
            for path in (symbols, *required, extra_owner_path):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "runtime contains debug-only files"):
                    probe.verify_debug_separation(HFT, "debug", native, owners, {*native, path})

    def test_debug_payload_is_not_allowed_in_runtime(self):
        symbols = "usr/lib/debug/.build-id/aa/bb.debug"
        native = {"usr/bin/countersyncd": NATIVE}
        probe.verify_debug_separation(HFT, "runtime", native, {}, set(native))
        with self.assertRaisesRegex(ValueError, "runtime contains debug-only files"):
            probe.verify_debug_separation(HFT, "runtime", native, {}, {*native, symbols})
        owners = {"all-debug.tar": {symbols: {}}, "openssh.source.tar": ["usr/bin/ssh"]}
        probe.verify_debug_separation(HFT, "debug", native, owners, set(native))
        for leak in (symbols, "usr/bin/ssh"):
            with self.assertRaisesRegex(ValueError, "runtime contains debug-only files"):
                probe.verify_debug_separation(HFT, "debug", native, owners, {*native, leak})


class HftInstalledCliTest(unittest.TestCase):
    @staticmethod
    def output(executable, option):
        if option == runtime.INVALID_OPTION:
            return subprocess.CompletedProcess([], 2, "", "error: unexpected argument '" + option + "' found")
        text = "Usage: countersyncd [OPTIONS]\n  --help\n  --version\n" if option == "--help" else "countersyncd 0.1.0\n"
        if executable == "countersyncd.sh":
            text = "countersyncd.sh: Starting /usr/bin/countersyncd\n" + text
        return subprocess.CompletedProcess([], 0, text, "")

    def test_cli_forwarding_and_negative_behavior_are_checked(self):
        with patch.object(runtime, "command", side_effect=self.output) as run:
            result = runtime.verify_cli()
        self.assertEqual(run.call_count, 8)
        self.assertEqual(result["scope"], "installed-cli")
        self.assertFalse(result["service_operation_tested"])
        for broken in (("countersyncd", "--help"), ("countersyncd", "--version"),
                       ("docker_init.sh", "--help"), ("countersyncd.sh", "--version"),
                       ("countersyncd", runtime.INVALID_OPTION), ("countersyncd.sh", runtime.INVALID_OPTION)):
            def wrong(executable, option):
                if (executable, option) == broken:
                    return subprocess.CompletedProcess([], 0, "unrelated output", "")
                return self.output(executable, option)
            with self.subTest(broken=broken), patch.object(runtime, "command", side_effect=wrong):
                with self.assertRaises(ValueError):
                    runtime.verify_cli()
        with patch.object(runtime, "command", side_effect=subprocess.TimeoutExpired("countersyncd", 15)):
            with self.assertRaises(subprocess.TimeoutExpired):
                runtime.verify_cli()

    def test_command_is_bounded_and_does_not_inherit_hft_overrides(self):
        with patch.object(runtime.subprocess, "run") as run:
            runtime.command("countersyncd.sh", "--help")
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["/usr/bin/countersyncd.sh", "--help"])
        self.assertEqual(kwargs["timeout"], 15)
        self.assertEqual(kwargs["env"], {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HFT_CONFIG_FILE": "/dev/null"})

    def test_installed_configuration_and_critical_process_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "usr/bin").mkdir(parents=True)
            (root / "etc/supervisor/conf.d").mkdir(parents=True)
            for name in runtime.SCRIPTS:
                shutil.copyfile(OWNER / name, root / "usr/bin" / name)
                (root / "usr/bin" / name).chmod(0o755)
            (root / "usr/bin/countersyncd").write_text("inert executable fixture")
            (root / "usr/bin/countersyncd").chmod(0o755)
            critical = root / "etc/supervisor/critical_processes"
            shutil.copyfile(OWNER / "critical_processes", critical)
            config = root / "etc/supervisor/conf.d/supervisord.conf"
            shutil.copyfile(OWNER / "supervisord.conf", config)
            runtime.verify_configuration(root)
            critical.write_text("program:other\n")
            with self.assertRaisesRegex(ValueError, "not a critical process"):
                runtime.verify_configuration(root)
            shutil.copyfile(OWNER / "critical_processes", critical)
            config.write_text(config.read_text().replace("exitcodes=0,125", "exitcodes=0"))
            with self.assertRaisesRegex(ValueError, "restart/startup contract"):
                runtime.verify_configuration(root)
            (root / "usr/bin/countersyncd").chmod(0o644)
            with self.assertRaisesRegex(ValueError, "Missing executable HFT file"):
                runtime.verify_configuration(root)


if __name__ == "__main__":
    unittest.main()
