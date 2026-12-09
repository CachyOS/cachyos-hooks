"""Live artifact checks shared by the local Limine validator candidate."""

from dataclasses import dataclass
from hashlib import file_digest
import os
from pathlib import Path
import re
import stat
import subprocess


class InvalidArtifacts(Exception):
    pass


class UnknownArtifacts(Exception):
    pass


@dataclass(frozen=True)
class PackageKernel:
    package: str
    release: str
    image: Path


@dataclass(frozen=True)
class CheckedKernel:
    package: str
    release: str
    kernel_digest: str
    initramfs_digest: str


_MODULE_FILE = re.compile(
    r"/usr/lib/modules/([A-Za-z0-9._+-]+)/(vmlinuz|modules\.builtin)"
)
_ARCHIVE_RELEASE = re.compile(
    r"(?:\./)?usr/lib/modules/([^/]+)/(modules\.dep\.bin|.+\.ko(?:\.[a-z0-9]+)?)"
)
_ENV = {"PATH": "/usr/bin", "LC_ALL": "C"}


def run(*args):
    return subprocess.run(
        args, stdin=subprocess.DEVNULL, capture_output=True, env=_ENV,
        text=True, timeout=60, check=False,
    )


def package_kernels(package_listing, root=Path("/")):
    """Use libalpm's installed file lists, including files absent on disk."""
    files = {}
    for line in package_listing.splitlines():
        package, sep, path = line.partition(" ")
        if not sep or not (match := _MODULE_FILE.fullmatch(path)):
            continue
        release, name = match.groups()
        if release in {".", ".."}:
            raise UnknownArtifacts("Package ownership contains an invalid kernel release path.")
        files.setdefault((package, release), set()).add(name)
    kernels = {}
    for (package, release), names in files.items():
        if names != {"vmlinuz", "modules.builtin"}:
            raise UnknownArtifacts("Package ownership does not identify a complete kernel.")
        if package in kernels:
            raise UnknownArtifacts("A package owns more than one kernel release.")
        image = root / "usr/lib/modules" / release / "vmlinuz"
        kernels[package] = PackageKernel(package, release, image)
    if not kernels:
        raise UnknownArtifacts("No package-owned kernel was identified.")
    return kernels


def check_archive_listing(output, kernel, *, allow_module_free=False):
    releases = set()
    module_seen = False
    for line in output.splitlines():
        match = _ARCHIVE_RELEASE.fullmatch(line)
        if match:
            releases.add(match[1])
            module_seen |= match[2] != "modules.dep.bin"
    if releases - {kernel.release}:
        raise InvalidArtifacts(f"{kernel.package}: initramfs contains another kernel release.")
    if not releases or not (module_seen or allow_module_free):
        raise UnknownArtifacts(f"{kernel.package}: initramfs module release is unverified.")


def digest(path, package):
    if path.resolve(strict=True) != path:
        raise UnknownArtifacts(f"{package}: boot artifact is reached through a symlink.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as image:
        initial = os.fstat(fd)
        if not stat.S_ISREG(initial.st_mode) or not initial.st_size:
            raise InvalidArtifacts(f"{package}: kernel or initramfs file is unusable.")
        checksum = file_digest(image, "blake2b").hexdigest()
        final = path.stat()
    if (initial.st_dev, initial.st_ino, initial.st_size, initial.st_ctime_ns) != (
        final.st_dev, final.st_ino, final.st_size, final.st_ctime_ns,
    ):
        raise UnknownArtifacts(f"{package}: boot artifact changed during verification.")
    return checksum


def check_kernel(entry, kernel, run_command=run, *, allow_module_free=False):
    try:
        for filename in ("modules.builtin", "modules.dep"):
            metadata = kernel.image.parent / filename
            if not stat.S_ISREG(metadata.stat(follow_symlinks=False).st_mode):
                raise InvalidArtifacts(f"{kernel.package}: installed module metadata is missing.")
        installed = digest(kernel.image, kernel.package)
        deployed = digest(entry.kernel.path, kernel.package)
        if installed != deployed:
            raise InvalidArtifacts(f"{kernel.package}: deployed kernel differs from {kernel.release}.")

        initramfs = digest(entry.initramfs.path, kernel.package)
        for artifact, checksum in ((entry.kernel, deployed), (entry.initramfs, initramfs)):
            if artifact.blake2b and artifact.blake2b != checksum:
                raise InvalidArtifacts(f"{kernel.package}: Limine artifact hash differs.")
        for early in entry.early_initrds:
            checksum = digest(early.path, kernel.package)
            if not early.blake2b:
                raise UnknownArtifacts(f"{kernel.package}: early initrd is unverified.")
            if early.blake2b != checksum:
                raise InvalidArtifacts(f"{kernel.package}: early initrd hash differs.")
        archive = run_command(
            "/usr/bin/bash", "-o", "pipefail", "/usr/bin/lsinitcpio",
            "--cpio", "--nocolor", "--list", str(entry.initramfs.path),
        )
        if archive.returncode < 0:
            raise UnknownArtifacts(f"{kernel.package}: initramfs inspection was interrupted.")
        if archive.returncode or archive.stderr:
            raise UnknownArtifacts(f"{kernel.package}: initramfs could not be fully inspected.")
        check_archive_listing(archive.stdout, kernel, allow_module_free=allow_module_free)
        if digest(entry.initramfs.path, kernel.package) != initramfs:
            raise UnknownArtifacts(f"{kernel.package}: initramfs changed during inspection.")
        return CheckedKernel(kernel.package, kernel.release, deployed, initramfs)
    except FileNotFoundError as error:
        if error.filename in ("/usr/bin/bash", "/usr/bin/lsinitcpio"):
            raise UnknownArtifacts("The initramfs inspection tool is unavailable.") from error
        raise InvalidArtifacts(f"{kernel.package}: kernel or initramfs artifact is missing.") from error
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise UnknownArtifacts(f"{kernel.package}: artifact inspection failed.") from error
