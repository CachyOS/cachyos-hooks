import fcntl
import os
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from validator.artifacts import UnknownArtifacts
from validator.check import check_inherited_boot_lock


class InheritedLockTests(unittest.TestCase):
    def setUp(self):
        self.file = self.enterContext(NamedTemporaryFile())
        self.fd = self.file.fileno()
        info = os.fstat(self.fd)
        self.path = self.enterContext(patch("validator.check.BOOT_PARTITION_LOCK"))
        # The fixture file belongs to the test runner. Simulate root
        # ownership of the path while inspecting real kernel lock state.
        self.path.stat.return_value = SimpleNamespace(
            st_mode=info.st_mode, st_uid=0, st_dev=info.st_dev, st_ino=info.st_ino,
        )

    def test_accepts_same_exclusively_locked_description_without_unlocking(self):
        fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        duplicate = os.dup(self.fd)
        try:
            self.assertEqual(check_inherited_boot_lock(duplicate), os.fstat(self.fd))
        finally:
            os.close(duplicate)
        with open(self.file.name, "rb") as contender:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_rejects_same_inode_when_description_is_not_locked(self):
        fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with open(self.file.name, "rb") as unlocked:
            with self.assertRaisesRegex(UnknownArtifacts, "not held exclusively"):
                check_inherited_boot_lock(unlocked.fileno())

    def test_rejects_a_shared_lock(self):
        fcntl.flock(self.fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        with self.assertRaisesRegex(UnknownArtifacts, "not held exclusively"):
            check_inherited_boot_lock(self.fd)

    def test_rejects_lock_path_replacement(self):
        fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with NamedTemporaryFile() as replacement:
            info = os.fstat(replacement.fileno())
            self.path.stat.return_value.st_ino = info.st_ino
            self.path.stat.return_value.st_dev = info.st_dev
            with self.assertRaisesRegex(UnknownArtifacts, "does not match"):
                check_inherited_boot_lock(self.fd)


if __name__ == "__main__":
    unittest.main()
