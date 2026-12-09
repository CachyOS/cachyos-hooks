"""Reconcile new boot files with evidence from a previous deployment."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re


class UnverifiedDeployment(ValueError):
    """The currently installed kernels lack sufficient deployment evidence."""


@dataclass(frozen=True)
class KernelEvidence:
    release: str
    kernel_hash: str
    initramfs_hash: str
    inputs_sha256: str
    entry_sha256: str
    package_version: str

    def __post_init__(self):
        for name, value in vars(self).items():
            if not isinstance(value, str) or not value.strip():
                raise UnverifiedDeployment(f"Missing or invalid kernel evidence: {name}.")


_KERNEL_TARGET = re.compile(
    r"usr/lib/modules/([A-Za-z0-9][A-Za-z0-9._+-]*)/(?:modules\.builtin|vmlinuz|extramodules/)"
)


def _packages_by_release(kernels: Mapping[str, KernelEvidence]) -> dict[str, str]:
    packages = {}
    for package, evidence in kernels.items():
        if evidence.release in packages:
            raise UnverifiedDeployment("A kernel release belongs to multiple packages.")
        packages[evidence.release] = package
    return packages


def _required_kernels(
    targets: Iterable[str],
    current: Mapping[str, KernelEvidence],
    previous: Mapping[str, KernelEvidence],
) -> set[str]:
    current_releases = _packages_by_release(current)
    previous_releases = _packages_by_release(previous)
    selected = set()
    retired = set()

    for target in targets:
        match = _KERNEL_TARGET.fullmatch(target) if isinstance(target, str) else None
        if match is None:
            raise UnverifiedDeployment(
                "The transaction includes a target outside known kernel paths."
            )
        release = match[1]
        current_package = current_releases.get(release)
        previous_package = previous_releases.get(release)
        if current_package is not None:
            if previous_package is not None and previous_package != current_package:
                raise UnverifiedDeployment("A targeted kernel release changed package ownership.")
            selected.add(current_package)
        elif previous_package is not None:
            retired.add(previous_package)
        else:
            raise UnverifiedDeployment("A targeted kernel release has unknown package ownership.")

    # A release upgrade can trigger both the old file's removal and the new
    # file's installation. The new release must select the same package.
    if retired - selected:
        raise UnverifiedDeployment(
            "A retired kernel release has no replacement target for its package."
        )
    if not selected:
        raise UnverifiedDeployment(
            "The transaction did not identify any installed kernel to rebuild."
        )
    return selected


def reused_kernels(
    manifest: Mapping[str, tuple[str, str, str]],
    current: Mapping[str, KernelEvidence],
    *,
    targets: Iterable[str] | None = None,
    previous: Mapping[str, KernelEvidence] | None = None,
    shared_inputs_match: bool = False,
) -> frozenset[str]:
    """Return the kernels covered by trusted earlier evidence after a targeted build.

    The caller authenticates the transaction and build report, checks current
    artifacts, and revalidates the previous deployment's input inventory before
    passing that evidence here. The input and entry digests must refer to the
    same audited producer profile in both deployments.
    """
    if not manifest:
        raise UnverifiedDeployment("The deployment manifest contains no fresh kernel builds.")
    for package, image in manifest.items():
        kernel = current.get(package)
        if kernel is None:
            raise UnverifiedDeployment(
                f"{package}: the manifest names a kernel outside the installed set."
            )
        if image != (kernel.release, kernel.kernel_hash, kernel.initramfs_hash):
            raise UnverifiedDeployment(
                f"{package}: the deployed boot files differ from the fresh build."
            )

    omitted = frozenset(current.keys() - manifest.keys())
    if not omitted:
        return omitted
    if previous is None:
        raise UnverifiedDeployment("There is no verified previous deployment to reuse.")
    if current.keys() != previous.keys():
        raise UnverifiedDeployment("The installed kernel package set changed.")
    if shared_inputs_match is not True:
        raise UnverifiedDeployment("The shared boot inputs changed or could not be verified.")
    if targets is None:
        raise UnverifiedDeployment("The transaction's rebuild targets are unavailable.")

    missing_builds = omitted & _required_kernels(targets, current, previous)
    if missing_builds:
        names = ", ".join(sorted(missing_builds))
        raise UnverifiedDeployment(f"Missing fresh builds for targeted kernels: {names}.")
    for package in sorted(omitted):
        if current[package] != previous[package]:
            raise UnverifiedDeployment(
                f"{package}: the previous kernel evidence no longer matches."
            )
    return omitted
