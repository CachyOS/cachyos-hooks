"""Local provider candidate for the boot check protocol."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import sys

from validator.artifacts import (
    InvalidArtifacts,
    UnknownArtifacts,
    check_kernel,
    digest,
    package_kernels,
    run,
)
from validator.transaction import current_alpm_transaction


BOOT_PARTITION_LOCK = Path("/run/lock/boot-partition.lock")


def check_inherited_boot_lock(fd):
    """Inspect the installer's flock without opening or unlocking it."""
    identity = os.fstat(fd)
    path = BOOT_PARTITION_LOCK.stat(follow_symlinks=False)
    if (not stat.S_ISREG(path.st_mode) or path.st_uid != 0
            or not os.path.samestat(path, identity)):
        raise UnknownArtifacts("Inherited descriptor does not match the boot partition lock.")
    info = Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines()
    if not any(line.startswith("lock:") and line.split()[2:5] == ["FLOCK", "ADVISORY", "WRITE"]
               for line in info):
        raise UnknownArtifacts("Inherited boot partition lock is not held exclusively.")
    return identity


def check_artifacts(topology, *, allow_module_free=False):
    listing = run("/usr/bin/pacman", "-Ql")
    listing.check_returncode()
    kernels = package_kernels(listing.stdout)
    entries = {entry.package: entry for entry in topology.entries}
    if kernels.keys() - entries.keys():
        raise InvalidArtifacts("An installed kernel has no managed boot entry.")
    if entries.keys() - kernels.keys():
        raise UnknownArtifacts("A managed boot entry has no installed kernel package.")
    checked = []
    unknown = None
    for package in sorted(kernels):
        try:
            checked.append(check_kernel(entries[package], kernels[package],
                                        allow_module_free=allow_module_free))
        except UnknownArtifacts as error:
            unknown = error
    if unknown is not None:
        raise unknown
    return checked


@contextmanager
def inspect_deployment(pacman_hook, *, exclusive=False, allow_module_free=False, inherited_fd=None):
    from validator.topology import discover_topology

    if os.geteuid() != 0:
        raise UnknownArtifacts("Boot verification requires access to the protected ESP.")
    database = run("/usr/bin/pacman-conf", "DBPath")
    database.check_returncode()
    db_dir = Path(database.stdout.strip())
    if not db_dir.is_absolute() or not db_dir.is_dir():
        raise UnknownArtifacts("Could not identify the active package database.")
    db_lock = db_dir / "db.lck"
    before = (db_dir / "local").stat()
    if db_lock.exists() != pacman_hook:
        raise UnknownArtifacts("Package database lock does not match the check context.")
    transaction = current_alpm_transaction(db_lock) if pacman_hook else None
    if pacman_hook and transaction is None:
        raise UnknownArtifacts("Could not verify which ALPM transaction owns the hook.")

    # Current Limine writers use this file for flock. Observe it without
    # creating a new lock domain if the deployment tools have never run.
    if inherited_fd is None:
        fd = os.open(BOOT_PARTITION_LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    else:
        fd = os.dup(inherited_fd)
    try:
        identity = os.fstat(fd)
        if inherited_fd is not None:
            check_inherited_boot_lock(fd)
        else:
            if not stat.S_ISREG(identity.st_mode) or identity.st_uid != 0:
                raise UnknownArtifacts("Boot partition lock is not a root-owned regular file.")
            fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        topology = discover_topology()
        original = topology.config_blake2b
        if digest(topology.config, "Limine") != original:
            raise UnknownArtifacts("Limine config changed during entry discovery.")
        kernels = check_artifacts(topology, allow_module_free=allow_module_free)
        final = (db_dir / "local").stat()
        if (digest(topology.config, "Limine") != original
                or not os.path.samestat(BOOT_PARTITION_LOCK.stat(follow_symlinks=False), identity)
                or not os.path.samestat(before, final)
                or before.st_mtime_ns != final.st_mtime_ns
                or db_lock.exists() != pacman_hook
                or (pacman_hook and current_alpm_transaction(db_lock) != transaction)):
            raise UnknownArtifacts("Boot or package state changed during verification.")
        if inherited_fd is not None:
            check_inherited_boot_lock(fd)
        yield topology, kernels, transaction
    finally:
        os.close(fd)


def assess(pacman_hook):
    with inspect_deployment(pacman_hook):
        # Positive authorization still requires production producer evidence.
        raise UnknownArtifacts("Live artifacts match. Deployment freshness remains unverified.")


def main(args):
    from validator.topology import TopologyInvalid, TopologyUnknown

    status = 0
    try:
        pacman_hook = args == ["--protocol=1", "--pacman-hook"]
        if not pacman_hook and args != ["--protocol=1"]:
            raise UnknownArtifacts("Unsupported boot-check invocation.")
        assess(pacman_hook)
    except (InvalidArtifacts, TopologyInvalid) as error:
        print(f"Boot check: {error}", file=sys.stderr)
        status = 1
    except (UnknownArtifacts, TopologyUnknown) as error:
        print(f"Boot check: {error}", file=sys.stderr)
        status = 2
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        print("Boot check: unable to inspect the system boot state.", file=sys.stderr)
        status = 2
    print(f"cachyos-boot-check-v1:{('valid', 'invalid', 'unknown')[status]}")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
