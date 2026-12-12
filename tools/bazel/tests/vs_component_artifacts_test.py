"""Prove component selection, artifact identity and disabled-debug behavior for VS builds."""

from contextlib import chdir
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.bazel.ci import vs_component_artifacts as components
from tools.bazel.ci.components import otel, swss


class ComponentHandoffTest(unittest.TestCase):
    def test_otel_component_suite_receives_both_release_baselines(self):
        with tempfile.TemporaryDirectory() as temporary, chdir(temporary):
            bundle = Path(temporary)
            for name in ("golden", "buildinfo", "package_test.py", "source_contract_test.py"):
                (bundle / name).touch()
            (bundle / "release-components.txt").write_text("receivers:\n")
            (bundle / "release-buildinfo.json").write_text('{"Deps": []}')
            # The released component suite reads the text inventory first and Go build info second.
            (bundle / "components_output_test.py").write_text(
                "import json, sys\nfrom pathlib import Path\n"
                "inventory, buildinfo = map(Path, sys.argv[1:])\n"
                "assert inventory.read_text() == 'receivers:\\n'\n"
                "assert json.loads(buildinfo.read_bytes()) == {'Deps': []}\n"
            )
            otel.verify(bundle, debug=True)

    def test_swss_query_location(self):
        """Read Bazel's line, column and target fields without treating them as part of the source path."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            anchor = root / "fpmsyncd/bgp_eoiu_marker.py"
            anchor.parent.mkdir()
            anchor.touch()
            suffix = ":1:1: source file @@sonic-swss+//fpmsyncd:bgp_eoiu_marker.py\n"
            self.assertEqual(swss.source_root(str(anchor) + suffix), root)
            for invalid in (str(anchor.relative_to(root)) + suffix, (str(anchor) + suffix) * 2):
                with self.subTest(location=invalid), self.assertRaisesRegex(ValueError, "one absolute"):
                    swss.source_root(invalid)

    def test_two_images_share_one_configured_component(self):
        module = SimpleNamespace(IMAGES=("a", "b"), RUNTIME={"runtime.tar": "//c:runtime"},
                                 DEBUG={"symbols.tar": "//c:symbols"})
        families = {"a": {"members": {"runtime": ()}}, "b": {"members": {"runtime": ()}}}
        revision = "f" * 40
        with tempfile.TemporaryDirectory() as scratch, patch.object(components, "components", return_value={"example": module}):
            root = Path(scratch)
            payload = root / "input"
            payload.write_bytes(b"VS package")
            directory = root / "components"
            directory.mkdir()
            self.assertEqual(components.targets(families), {"//c:runtime"})
            components.publish(directory, families, {"//c:runtime": payload}, revision, "amd64",
                               {"//tools/bazel/oci:image_version": "test"})
            bundle = directory / "example"
            self.assertIs(components.verify_inputs("example", bundle, revision, False), module)
            (root / "selection.json").write_text(json.dumps({"components": ["example"]}))
            steps = {"component_example": {"outputs": {"artifact-id": "10"}}}
            self.assertEqual(components.matrix(directory, steps)["include"],
                             [{"component": "example", "artifact_id": "10", "debug": "n"}])
            with self.assertRaises(ValueError):
                components.verify_inputs("example", bundle, "e" * 40, False)
            with self.assertRaises(ValueError):
                components.verify_inputs("example", bundle, revision, True)
            (bundle / "runtime.tar").write_bytes(b"substitute")
            with self.assertRaises(ValueError):
                components.verify_inputs("example", bundle, revision, False)
            families["b"]["members"]["debug"] = ()
            self.assertEqual(components.targets(families), {"//c:runtime", "//c:symbols"})

    def test_all_configured_component_uploads_precede_matrix_selection(self):
        """The matrix can reference an artifact ID only after its upload has completed."""
        import yaml

        workflow = Path(__file__).resolve().parents[3] / ".github/workflows/bazel-oci.yml"
        producer = yaml.safe_load(workflow.read_text())["jobs"]["vs_container"]
        steps = producer["steps"]
        matrix_index = next(i for i, step in enumerate(steps) if step.get("id") == "component_matrix")
        uploads = {step["id"].removeprefix("component_"): step for step in steps[:matrix_index]
                   if step.get("id", "").startswith("component_")}
        self.assertEqual(set(uploads), set(components.components()))
        for name, step in uploads.items():
            with self.subTest(component=name):
                self.assertIn("upload-artifact@", step["uses"])
                self.assertTrue(step["with"]["path"].endswith("/components/" + name + "/"))
                if getattr(components.components()[name], "REUSABLE_WORKFLOW", False):
                    self.assertEqual(producer["outputs"][name + "_artifact_id"],
                                     "${{ steps.component_" + name + ".outputs.artifact-id }}")
