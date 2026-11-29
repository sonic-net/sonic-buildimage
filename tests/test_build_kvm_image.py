from pathlib import Path
import subprocess
import tempfile
import unittest


MIB = 1024 * 1024
SCRIPT = Path(__file__).resolve().parents[1] / "scripts/build_kvm_image.sh"


class InstallerDiskSizeTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.installer = self.root / "sonic installer.bin"

    def prepare(self, installer):
        definitions = SCRIPT.read_text().split("\napt-get install", 1)[0]
        mocks = """
fallocate() { printf 'ALLOCATED_SIZE=%s\\n' "$2"; }
mkfs.ext2() { :; }
mktemp() { printf '%s\\n' /unused; }
mount() { :; }
cp() { :; }
umount() { :; }
prepare_installer_disk
"""
        return subprocess.run(
            [
                "bash", "-e", "-c", definitions + mocks,
                "test", "disk", "iso", str(installer), "16", "BIOS",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

    def make_installer(self, size):
        with self.installer.open("wb") as stream:
            stream.truncate(size)

    def allocated_bytes(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        allocation = next(
            line.split("=", 1)[1]
            for line in result.stdout.splitlines()
            if line.startswith("ALLOCATED_SIZE=")
        )
        return int(allocation.rstrip("M")) * MIB

    def test_small_installer_preserves_existing_minimum(self):
        self.make_installer(MIB)
        self.assertEqual(
            self.allocated_bytes(self.prepare(self.installer)), 6144 * MIB
        )

    def test_large_installer_has_filesystem_headroom(self):
        size = 6144 * MIB + 1
        self.make_installer(size)
        allocated = self.allocated_bytes(self.prepare(self.installer))
        self.assertGreaterEqual(allocated, size + size // 5 + 128 * MIB)

    def test_symlink_uses_installer_content_size(self):
        size = 7168 * MIB
        self.make_installer(size)
        link = self.root / "installer-link"
        link.symlink_to(self.installer)
        allocated = self.allocated_bytes(self.prepare(link))
        self.assertGreaterEqual(allocated, size + size // 5 + 128 * MIB)

    def test_missing_installer_fails_before_allocation(self):
        result = self.prepare(self.installer)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("ALLOCATED_SIZE=", result.stdout)


if __name__ == "__main__":
    unittest.main()
