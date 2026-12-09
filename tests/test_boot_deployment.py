from dataclasses import replace
import unittest

from boot_deployment import KernelEvidence, UnverifiedDeployment, reused_kernels


def module_path(release, filename="modules.builtin"):
    return f"usr/lib/modules/{release}/{filename}"


def fresh_build(evidence):
    return evidence.release, evidence.kernel_hash, evidence.initramfs_hash


class ReuseTests(unittest.TestCase):
    def setUp(self):
        standard = KernelEvidence(
            "6.19.1-cachyos", "kernel", "initramfs", "inputs", "entry", "6.19.1-1"
        )
        lts = replace(standard, release="6.18.2-cachyos-lts", package_version="6.18.2-1")
        self.previous = {"linux-cachyos": standard, "linux-cachyos-lts": lts}
        self.current = self.previous | {"linux-cachyos-lts": replace(
            lts, release="6.18.3-cachyos-lts", package_version="6.18.3-1", kernel_hash="new kernel"
        )}
        self.manifest = {"linux-cachyos-lts": fresh_build(self.current["linux-cachyos-lts"])}
        self.targets = [module_path("6.18.3-cachyos-lts"), module_path("6.18.2-cachyos-lts")]

    def reconcile(self, **options):
        defaults = dict(targets=self.targets, previous=self.previous, shared_inputs_match=True)
        return reused_kernels(self.manifest, self.current, **(defaults | options))

    def test_targeted_upgrade_reuses_the_untouched_kernel(self):
        self.assertEqual(self.reconcile(), frozenset({"linux-cachyos"}))
        self.targets.append(module_path("6.18.3-cachyos-lts", "vmlinuz"))
        self.assertEqual(self.reconcile(), frozenset({"linux-cachyos"}))

    def test_complete_matching_manifest_can_finish_without_previous_evidence(self):
        manifest = {package: fresh_build(evidence) for package, evidence in self.current.items()}
        self.assertEqual(reused_kernels(manifest, self.current), frozenset())

    def test_empty_manifest_is_rejected(self):
        self.manifest.clear()
        with self.assertRaisesRegex(UnverifiedDeployment, "no fresh kernel builds"):
            self.reconcile()

    def test_manifest_may_only_name_installed_kernels(self):
        self.manifest["unknown-kernel"] = next(iter(self.manifest.values()))
        with self.assertRaisesRegex(UnverifiedDeployment, "outside the installed set"):
            self.reconcile()

    def test_manifest_release_and_hashes_must_match(self):
        fresh = self.manifest["linux-cachyos-lts"]
        for changed in range(len(fresh)):
            with self.subTest(changed=changed):
                self.manifest["linux-cachyos-lts"] = tuple(
                    "different" if index == changed else value for index, value in enumerate(fresh)
                )
                with self.assertRaisesRegex(UnverifiedDeployment, "differ from the fresh build"):
                    self.reconcile()

    def test_same_version_reinstall_requires_fresh_evidence_for_its_target(self):
        self.current = self.previous.copy()
        self.manifest = {"linux-cachyos": fresh_build(self.current["linux-cachyos"])}
        with self.assertRaisesRegex(UnverifiedDeployment, "targeted kernels: linux-cachyos-lts"):
            self.reconcile(targets=[module_path("6.18.2-cachyos-lts")])

    def test_same_version_reinstall_can_reuse_other_kernels_after_fresh_build(self):
        self.current = self.previous.copy()
        self.manifest = {"linux-cachyos-lts": fresh_build(self.current["linux-cachyos-lts"])}
        reused = self.reconcile(targets=[module_path("6.18.2-cachyos-lts")])
        self.assertEqual(reused, frozenset({"linux-cachyos"}))

    def test_two_kernel_targets_can_reuse_a_third_kernel(self):
        standard = self.current["linux-cachyos"]
        other = replace(standard, release="6.19.1-other")
        self.previous["linux-other"] = self.current["linux-other"] = other
        self.targets.append(module_path(standard.release, "extramodules/"))
        self.manifest["linux-cachyos"] = fresh_build(standard)
        self.assertEqual(self.reconcile(), frozenset({"linux-other"}))

        del self.manifest["linux-cachyos"]
        with self.assertRaisesRegex(UnverifiedDeployment, "targeted kernels: linux-cachyos"):
            self.reconcile()

    def test_installed_package_set_must_match_the_previous_deployment(self):
        self.previous.pop("linux-cachyos")
        with self.assertRaisesRegex(UnverifiedDeployment, "kernel package set changed"):
            self.reconcile()

    def test_partial_manifest_requires_a_verified_prior_deployment(self):
        with self.assertRaisesRegex(UnverifiedDeployment, "no verified previous deployment"):
            self.reconcile(previous=None)

    def test_shared_input_change_requires_fresh_evidence_for_all_kernels(self):
        with self.assertRaisesRegex(UnverifiedDeployment, "shared boot inputs changed"):
            self.reconcile(shared_inputs_match=False)

    def test_shared_input_agreement_must_be_explicit(self):
        for value in ("false", 1, None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(UnverifiedDeployment, "shared boot inputs changed"):
                    self.reconcile(shared_inputs_match=value)

    def test_kernel_evidence_requires_all_fields(self):
        standard = self.previous["linux-cachyos"]
        for field in vars(standard):
            for value in ("", " ", None, 1):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(UnverifiedDeployment, field):
                        replace(standard, **{field: value})

    def test_untouched_kernel_must_match_all_of_its_previous_evidence(self):
        standard = self.previous["linux-cachyos"]
        for field in vars(standard):
            with self.subTest(field=field):
                self.current["linux-cachyos"] = replace(standard, **{field: "different"})
                with self.assertRaisesRegex(
                    UnverifiedDeployment, "previous kernel evidence no longer matches"
                ):
                    self.reconcile()

    def test_missing_or_empty_targets_cannot_support_reuse(self):
        with self.assertRaisesRegex(UnverifiedDeployment, "targets are unavailable"):
            self.reconcile(targets=None)
        with self.assertRaisesRegex(UnverifiedDeployment, "did not identify any installed kernel"):
            self.reconcile(targets=[])

    def test_shared_and_unrecognized_targets_cannot_support_reuse(self):
        for target in (
            "mkinitcpio", "etc/mkinitcpio.conf", module_path("6.18.3-cachyos-lts", "other/")
        ):
            with self.subTest(target=target):
                with self.assertRaisesRegex(UnverifiedDeployment, "outside known kernel paths"):
                    self.reconcile(targets=self.targets + [target])

    def test_target_without_known_kernel_owner_cannot_support_reuse(self):
        with self.assertRaisesRegex(UnverifiedDeployment, "unknown package ownership"):
            self.reconcile(targets=self.targets + [module_path("6.18.4-cachyos-lts")])

    def test_retired_release_requires_a_new_target_for_its_package(self):
        self.manifest = {"linux-cachyos": fresh_build(self.current["linux-cachyos"])}
        targets = [module_path("6.19.1-cachyos"), module_path("6.18.2-cachyos-lts")]
        with self.assertRaisesRegex(UnverifiedDeployment, "no replacement target for its package"):
            self.reconcile(targets=targets)

    def test_duplicate_releases_cannot_support_reuse(self):
        releases = ((self.current, "6.18.3-cachyos-lts"), (self.previous, "6.18.2-cachyos-lts"))
        for state, release in releases:
            with self.subTest(release=release):
                original = state["linux-cachyos"]
                state["linux-cachyos"] = replace(original, release=release)
                with self.assertRaisesRegex(
                    UnverifiedDeployment, "release belongs to multiple packages"
                ):
                    self.reconcile()
                state["linux-cachyos"] = original

    def test_release_moving_between_packages_cannot_support_reuse(self):
        self.previous["linux-cachyos"] = replace(
            self.previous["linux-cachyos"], release="6.18.3-cachyos-lts"
        )
        with self.assertRaisesRegex(UnverifiedDeployment, "changed package ownership"):
            self.reconcile()


if __name__ == "__main__":
    unittest.main()
