import hashlib
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from validator.artifacts import (
    InvalidArtifacts,
    UnknownArtifacts,
    check_kernel,
    package_kernels,
)


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        listing = (
            "linux-cachyos /usr/lib/modules/new-release/vmlinuz\n"
            "linux-cachyos /usr/lib/modules/new-release/modules.builtin\n"
            "linux-cachyos-headers /usr/lib/modules/new-release/build/vmlinuz\n"
        )
        self.kernel = package_kernels(listing, self.root)["linux-cachyos"]
        self.kernel.image.parent.mkdir(parents=True)
        self.kernel.image.write_bytes(b"new kernel")
        for name in ("modules.builtin", "modules.dep"):
            (self.kernel.image.parent / name).touch()
        self.image = self.root / "vmlinuz"
        self.image.write_bytes(b"new kernel")
        self.archive = self.root / "initramfs"
        self.archive.write_bytes(b"test archive")
        self.entry = SimpleNamespace(
            kernel=SimpleNamespace(path=self.image, blake2b=None),
            initramfs=SimpleNamespace(path=self.archive, blake2b=None),
            early_initrds=(),
        )
        self.result = CompletedProcess(
            [], 0, "usr/lib/modules/new-release/kernel/vfat.ko.zst\n", "",
        )

    def check(self, *, allow_module_free=False):
        return check_kernel(self.entry, self.kernel, lambda *_: self.result,
                            allow_module_free=allow_module_free)

    def test_checks_matching_pair_against_package_metadata(self):
        result = self.check()
        self.assertEqual(result.release, "new-release")
        self.assertEqual(result.kernel_digest, hashlib.blake2b(b"new kernel").hexdigest())

    def test_preserved_kernel_cannot_satisfy_new_package(self):
        old = self.root / "usr/lib/modules/old-release"
        old.mkdir()
        (old / "vmlinuz").write_bytes(b"old kernel")
        (old / "modules.builtin").touch()
        self.image.write_bytes(b"old kernel")
        with self.assertRaisesRegex(InvalidArtifacts, "differs from new-release"):
            self.check()

    def test_matching_kernel_with_wrong_archive_release(self):
        self.result.stdout = "usr/lib/modules/old-release/modules.dep.bin\n"
        with self.assertRaisesRegex(InvalidArtifacts, "another kernel release"):
            self.check()

    def test_archive_listing_may_succeed_before_decompressor_fails(self):
        self.result.stderr = "zstd: premature end"
        with self.assertRaisesRegex(UnknownArtifacts, "fully inspected"):
            self.check()

    def test_module_free_only_inside_verified_fixture(self):
        self.result.stdout = "usr/lib/modules/new-release/modules.dep.bin\n"
        with self.assertRaisesRegex(UnknownArtifacts, "module release is unverified"):
            self.check()
        self.assertEqual(self.check(allow_module_free=True).release, "new-release")

    def test_missing_and_bad_hash_are_invalid(self):
        self.entry.initramfs.blake2b = "0" * 128
        with self.assertRaisesRegex(InvalidArtifacts, "artifact hash"):
            self.check()
        self.archive.unlink()
        with self.assertRaisesRegex(InvalidArtifacts, "artifact is missing"):
            self.check()

    def test_symlink_does_not_authorize_boot(self):
        self.archive.unlink()
        self.archive.symlink_to(self.kernel.image)
        with self.assertRaisesRegex(UnknownArtifacts, "symlink"):
            self.check()


if __name__ == "__main__":
    unittest.main()
