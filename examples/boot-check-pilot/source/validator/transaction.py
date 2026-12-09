"""Identify the pacman lock owner from inside a supported ALPM hook."""

from dataclasses import dataclass
import os
from pathlib import Path
import stat


@dataclass(frozen=True)
class AlpmTransaction:
    pid: int
    start_time: int
    lock_device: int
    lock_inode: int


def _parent_and_start(pid_dir):
    # /proc/PID/stat encloses comm in parentheses, including embedded spaces.
    _, separator, suffix = (pid_dir / "stat").read_text().rpartition(") ")
    fields = suffix.split()
    if not separator or len(fields) < 20:
        raise ValueError("Unexpected proc stat payload")
    return int(fields[1]), int(fields[19])


def current_alpm_transaction(db_lock, *, proc=Path("/proc"), parent=None):
    """Return identity only for a live pacman ancestor holding this lock inode."""
    lock = db_lock.stat(follow_symlinks=False)
    if lock.st_uid != 0 or not stat.S_ISREG(lock.st_mode):
        return None
    parent = os.getppid() if parent is None else parent
    for _ in range(32):
        if parent <= 1:
            return None
        pid_dir = proc / str(parent)
        try:
            next_parent, start_time = _parent_and_start(pid_dir)
            executable = (pid_dir / "exe").readlink()
        except FileNotFoundError:
            return None
        if executable == Path("/usr/bin/pacman") and pid_dir.stat().st_uid == 0:
            for descriptor in (pid_dir / "fd").iterdir():
                try:
                    matches = os.path.samestat(descriptor.stat(), lock)
                except FileNotFoundError:
                    continue
                if not matches:
                    continue
                if (_parent_and_start(pid_dir) != (next_parent, start_time)
                        or not os.path.samestat(db_lock.stat(), lock)):
                    return None
                return AlpmTransaction(parent, start_time, lock.st_dev, lock.st_ino)
            return None
        parent = next_parent
    return None
