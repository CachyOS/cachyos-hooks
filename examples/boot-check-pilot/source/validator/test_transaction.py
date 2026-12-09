from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from validator.transaction import current_alpm_transaction


class TransactionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.lock = self.root / "db.lck"
        self.lock.touch()
        self.proc = self.root / "proc"
        self.owner = self.process(2000, 1, "/usr/bin/pacman")
        self.process(3000, 2000, "/usr/bin/bash")
        self.descriptor = self.owner / "fd" / "4"
        self.descriptor.symlink_to(self.lock)

        original_stat = Path.stat

        def root_owned(path, **kwargs):
            info = original_stat(path, **kwargs)
            if path in (self.lock, self.owner):
                fields = list(info)
                fields[4] = 0
                return os.stat_result(fields)
            return info

        mocked_stat = patch.object(Path, "stat", root_owned)
        mocked_stat.start()
        self.addCleanup(mocked_stat.stop)

    def process(self, pid, parent, executable):
        directory = self.proc / str(pid)
        (directory / "fd").mkdir(parents=True)
        (directory / "exe").symlink_to(executable)
        fields = ["S", str(parent), *(["0"] * 17), str(pid * 5)]
        (directory / "stat").write_text(f"{pid} (test proc) {' '.join(fields)}\n")
        return directory

    def test_matches_the_same_ancestor_and_lock_in_pre_and_post(self):
        pre = current_alpm_transaction(self.lock, proc=self.proc, parent=3000)
        self.process(4000, 2000, "/usr/bin/bash")
        post = current_alpm_transaction(self.lock, proc=self.proc, parent=4000)
        self.assertIsNotNone(pre)
        self.assertEqual(pre, post)
        self.assertEqual((pre.pid, pre.start_time), (2000, 10000))

    def test_replaced_lock_path_cannot_match_the_old_open_inode(self):
        old = self.lock.rename(self.root / "old.lock")
        self.descriptor.unlink()
        self.descriptor.symlink_to(old)
        self.lock.touch()
        self.assertIsNone(current_alpm_transaction(self.lock, proc=self.proc, parent=3000))

    def test_caller_without_pacman_ancestor_is_unknown(self):
        self.process(5000, 1, "/usr/bin/bash")
        self.assertIsNone(current_alpm_transaction(self.lock, proc=self.proc, parent=5000))


if __name__ == "__main__":
    unittest.main()
