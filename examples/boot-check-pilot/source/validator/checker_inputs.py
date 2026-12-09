"""Capture inputs for the pinned, offline mkinitcpio VM profile."""

from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import stat

from validator.artifacts import UnknownArtifacts


_SHARED_PATHS = (
    "/etc/boot/hooks", "/etc/crypttab.initramfs", "/etc/default/limine",
    "/etc/fstab", "/etc/fstab.initramfs", "/etc/initcpio", "/etc/kernel/cmdline",
    "/etc/limine-entry-tool.conf", "/etc/limine-entry-tool.d", "/etc/mkinitcpio.conf",
    "/etc/mkinitcpio.conf.d", "/etc/modprobe.d", "/etc/pacman.d/hooks",
    "/etc/vconsole.conf", "/usr/bin/mkinitcpio", "/usr/lib/firmware",
    "/usr/lib/initcpio", "/usr/lib/modprobe.d", "/usr/lib/limine",
    "/usr/share/limine-entry-tool.d",
)


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _file_hash(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_uid != 0:
            raise UnknownArtifacts(f"Unexpected VM build input type or ownership: {path}")
        result = file_digest(stream, "sha256").hexdigest()
        after = path.stat(follow_symlinks=False)
        if (not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns
                or before.st_size != after.st_size):
            raise UnknownArtifacts(f"VM build input changed during inspection: {path}")
        return result


def _add_path(checksum, path):
    try:
        status = path.lstat()
    except FileNotFoundError:
        checksum.update(_encode([str(path), "missing"]) + b"\n")
        return
    if status.st_uid != 0:
        raise UnknownArtifacts(f"Unexpected VM build input ownership: {path}")
    if stat.S_ISDIR(status.st_mode):
        checksum.update(_encode([str(path), "directory"]) + b"\n")
        for child in sorted(path.iterdir()):
            _add_path(checksum, child)
    else:
        if path.is_symlink():
            link = str(path.readlink())
            # The fixture permits file aliases in stock firmware and hook trees.
            # It rejects other target types instead of walking through aliases.
            target = path.resolve(strict=True)
        else:
            link = None
            target = path
        checksum.update(_encode([str(path), link, status.st_mode, _file_hash(target)]) + b"\n")
    final = path.lstat()
    if not os.path.samestat(status, final) or status.st_ctime_ns != final.st_ctime_ns:
        raise UnknownArtifacts(f"VM build input changed during inspection: {path}")


def fingerprints(versions, releases):
    shared = sha256(_encode({name: version for name, version in versions.items()
                            if name not in releases}) + b"\n")
    for path in _SHARED_PATHS:
        _add_path(shared, Path(path))
    kernels = {}
    for package, release in releases.items():
        checksum = sha256()
        directory = Path("/usr/lib/modules") / release
        if not directory.is_dir() or directory.is_symlink():
            raise UnknownArtifacts(f"Unexpected VM module directory for {package}.")
        _add_path(checksum, directory)
        kernels[package] = checksum.hexdigest()
    return shared.hexdigest(), kernels
