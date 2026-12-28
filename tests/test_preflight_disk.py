import importlib.util
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

MODULE_PATH = Path(__file__).parents[1] / "scripts" / "preflight_disk.py"
SPEC = importlib.util.spec_from_file_location("preflight_disk", MODULE_PATH)
pf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pf)

MB = pf.MB


def write(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class Args:
    def __init__(self, repo, **kw):
        self.repo = repo
        self.platform = "broadcom"
        self.target_path = "target"
        self.docker_root = os.path.join(repo, "fsroot.docker.trixie")
        self.slave_image = "sonic-slave-trixie:tag"
        self.dpkg_cache = os.path.join(repo, "cache")
        self.dpkg_cache_method = "none"
        self.version_cache = os.path.join(repo, "cache", "vcache")
        self.version_cache_method = "none"
        self.bazel_cache = ""
        self.nested_in_image_store = False
        self.__dict__.update(kw)


def fake_run(docker_ok=True, image_present=False, submodules=()):
    def run(cmd):
        if cmd[0] == "docker" and not docker_ok:
            return None, "permission denied"
        if cmd[:2] == ["docker", "info"]:
            return '{"DockerRootDir": "/var/lib/docker", "DriverStatus": [["Backing Filesystem", "extfs"]]}', None
        if cmd[:3] == ["docker", "image", "inspect"]:
            return ("sha256:x", None) if image_present else (None, "no such image")
        if "--get-regexp" in cmd:
            return "".join("submodule.%s.path %s\n" % (p.replace("/", "-"), p) for p in submodules), None
        if "--git-common-dir" in cmd:
            return ".git\n", None
        return None, "unexpected"
    return run


class PreflightTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        env = {"SONIC_PREFLIGHT_EST_TARGET_GB": "0.05", "SONIC_PREFLIGHT_EST_DPKG_CACHE_GB": "0.05",
               "SONIC_PREFLIGHT_EST_VERSION_CACHE_GB": "0.05"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def items(self, run=None, **kw):
        with mock.patch.object(pf, "run", run or fake_run()):
            items, warnings = pf.build_items(Args(self.repo, **kw))
        return {i.name: i for i in items}, warnings

    def test_target_credit_for_existing_files(self):
        write(os.path.join(self.repo, "target", "a.bin"), 20 * MB)
        it, _ = self.items()
        out = it["output (target/)"]
        self.assertEqual(out.fresh, int(0.05 * pf.GB))
        self.assertLess(out.now, out.fresh - 15 * MB)

    def test_existing_output_larger_than_estimate_needs_nothing(self):
        write(os.path.join(self.repo, "target", "a.bin"), 80 * MB)
        it, _ = self.items()
        self.assertEqual(it["output (target/)"].now, 0)

    def test_slave_image_present_needs_nothing(self):
        it, _ = self.items(run=fake_run(image_present=True))
        self.assertGreater(it["slave image"].fresh, 0)
        self.assertEqual(it["slave image"].now, 0)

    def test_slave_image_missing_needs_full_estimate(self):
        it, _ = self.items(run=fake_run(image_present=False))
        self.assertEqual(it["slave image"].now, it["slave image"].fresh)

    def test_docker_unreachable_is_reported_not_fatal(self):
        it, warnings = self.items(run=fake_run(docker_ok=False))
        self.assertNotIn("slave image", it)
        self.assertTrue(any("docker unreachable" in w for w in warnings))

    def test_nested_store_and_rootfs_get_no_credit(self):
        write(os.path.join(self.repo, "fsroot-broadcom", "big"), 30 * MB)
        it, _ = self.items()
        for name in ("nested dockerd store", "image rootfs"):
            self.assertEqual(it[name].now, it[name].fresh)

    def gitmodules(self, workdir, entries):
        write_text(os.path.join(workdir, ".gitmodules"),
              "".join('[submodule "%s"]\n\tpath = %s\n\turl = x\n' % e for e in entries))

    def states(self):
        with mock.patch.object(pf, "run", fake_run()):
            rows, unseen = pf.submodule_state(self.repo)
        return {p: (f, n) for p, f, n in rows}, unseen

    def test_submodule_states(self):
        os.makedirs(os.path.join(self.repo, "a/initialised"))
        write_text(os.path.join(self.repo, "a/initialised/.git"), "gitdir: ../../.git/modules/init\n")
        os.makedirs(os.path.join(self.repo, ".git/modules/history"))
        self.gitmodules(self.repo, [("init", "a/initialised"), ("history", "b/history-only"), ("absent", "c/absent")])
        state, unseen = self.states()
        full = pf.SUBMODULE_GITDIR_DEFAULT_MB * MB
        self.assertEqual(state["a/initialised"], (2 * full, 0))
        self.assertEqual(state["b/history-only"], (2 * full, full))
        self.assertEqual(state["c/absent"], (2 * full, 2 * full))
        self.assertTrue(unseen)   # two parents are not checked out, so their children are invisible

    def test_nested_submodules_are_found_under_the_parents_gitdir(self):
        # The child's git directory is <parent gitdir>/modules/<child name>.
        os.makedirs(os.path.join(self.repo, ".git/modules/parent/modules/child"))
        write_text(os.path.join(self.repo, "p/.git"), "gitdir: ../.git/modules/parent\n")
        self.gitmodules(self.repo, [("parent", "p")])
        self.gitmodules(os.path.join(self.repo, "p"), [("child", "sub/child")])
        state, unseen = self.states()
        full = pf.SUBMODULE_GITDIR_DEFAULT_MB * MB
        self.assertEqual(state["p"], (2 * full, 0))
        self.assertEqual(state["p/sub/child"], (2 * full, full))   # history cached, no checkout
        self.assertTrue(unseen)   # the checked-out child's own children are not known either

    def test_fully_checked_out_tree_has_nothing_unseen(self):
        os.makedirs(os.path.join(self.repo, ".git/modules/a"))
        write_text(os.path.join(self.repo, "a/.git"), "gitdir: ../.git/modules/a\n")
        self.gitmodules(self.repo, [("a", "a")])
        state, unseen = self.states()
        self.assertEqual(state["a"][1], 0)
        self.assertFalse(unseen)

    def test_allowance_added_when_children_are_not_visible(self):
        self.gitmodules(self.repo, [("absent", "c/absent")])
        it, _ = self.items()
        full = pf.SUBMODULE_GITDIR_DEFAULT_MB * MB
        self.assertEqual(it["git submodules"].now, 2 * (2 * full) // 2 + pf.NESTED_ALLOWANCE_MB * MB)
        self.assertIn("allowance", it["git submodules"].note)

    def test_gitmodules_parser_handles_odd_names(self):
        text = '[submodule "a b.c"]\n\tpath = x/y z\n[submodule "n"]\n\turl = u\n\tpath = "q"\n'
        self.assertEqual(pf.parse_gitmodules(text), [("a b.c", "x/y z"), ("n", "q")])

    def test_containerd_root_single_and_double_quotes(self):
        self.assertEqual(pf.parse_containerd_root("version = 4\nroot = '/data/containerd'\nstate = '/run/c'\n"),
                         "/data/containerd")
        self.assertEqual(pf.parse_containerd_root('root = "/old/style"\n'), "/old/style")

    def test_containerd_root_ignores_indented_keys_and_missing(self):
        self.assertIsNone(pf.parse_containerd_root("[plugins]\n  root = '/nested'\n"))
        self.assertIsNone(pf.parse_containerd_root(""))
        self.assertIsNone(pf.parse_containerd_root(None))

    def containerd_run(self, cfg):
        def run(cmd):
            if cmd[:2] == ["docker", "info"]:
                return '{"DockerRootDir": "/var/lib/docker", "DriverStatus": [["driver-type", "io.containerd.snapshotter.v1"]]}', None
            return (cfg, None) if cfg is not None else (None, "permission denied")
        return run

    def test_containerd_root_read_from_config(self):
        with mock.patch.object(pf, "run", self.containerd_run("root = '/data/containerd'\n")):
            path, what, err = pf.docker_image_store()
        self.assertEqual((path, what, err), ("/data/containerd", "containerd root", None))

    def test_containerd_fallback_says_it_is_assumed(self):
        with mock.patch.object(pf, "run", self.containerd_run(None)):
            path, what, err = pf.docker_image_store()
        self.assertEqual(path, pf.CONTAINERD_DEFAULT_ROOT)
        self.assertIn("ASSUMED", what)

    def test_unparseable_docker_info_is_a_warning_not_a_crash(self):
        for garbage in ("not json", "[]", "null", '{"DriverStatus": 5}'):
            with mock.patch.object(pf, "run", lambda cmd, g=garbage: (g, None)):
                path, what, err = pf.docker_image_store()
            self.assertIsNone(path)
            self.assertIn("could not be understood", err)

    def test_nested_store_in_image_store_when_not_mounted(self):
        it, _ = self.items(nested_in_image_store=True)
        self.assertEqual(it["nested dockerd store"].path, "/var/lib/docker")

    def test_nested_store_skipped_with_warning_when_image_store_unknown(self):
        it, warnings = self.items(run=fake_run(docker_ok=False), nested_in_image_store=True)
        self.assertNotIn("nested dockerd store", it)
        self.assertTrue(any("nested dockerd store" in w for w in warnings))

    def test_caches_skipped_when_disabled(self):
        it, _ = self.items()
        self.assertNotIn("dpkg cache", it)
        self.assertNotIn("version cache", it)
        self.assertNotIn("bazel cache", it)

    def test_nested_cache_is_not_credited_to_parent(self):
        write(os.path.join(self.repo, "cache", "vcache", "v"), 40 * MB)
        it, _ = self.items(dpkg_cache_method="rwcache", version_cache_method="rwcache")
        self.assertEqual(it["dpkg cache"].now, it["dpkg cache"].fresh)
        self.assertLess(it["version cache"].now, it["version cache"].fresh - 30 * MB)

    def test_symlinked_cache_path_is_measured_through_the_link(self):
        write(os.path.join(self.repo, "real", "blob"), 40 * MB)
        os.symlink(os.path.join(self.repo, "real"), os.path.join(self.repo, "link"))
        self.assertGreater(pf.dir_size(os.path.join(self.repo, "link")), 30 * MB)

    def test_same_partition_accumulates_into_one_row(self):
        it, _ = self.items()
        local = [i for n, i in it.items() if n != "slave image"]  # lives under /var/lib/docker
        parts = pf.accumulate(local)
        self.assertEqual(len(parts), 1)
        part = next(iter(parts.values()))
        self.assertEqual(part["now"], sum(i.now for i in local))

    def test_verdict_and_exit_code(self):
        argv = ["--repo", self.repo, "--docker-root", os.path.join(self.repo, "fsroot.docker.trixie")]
        with mock.patch.object(pf, "run", fake_run()), redirect_stdout(io.StringIO()) as out:
            with mock.patch.object(pf, "free_bytes", return_value=1 * pf.GB):
                self.assertEqual(pf.main(argv), 1)
                self.assertEqual(pf.main(argv + ["--warn-only"]), 0)
            with mock.patch.object(pf, "free_bytes", return_value=10000 * pf.GB):
                self.assertEqual(pf.main(argv), 0)
        self.assertIn("SHORT by", out.getvalue())


if __name__ == "__main__":
    unittest.main()
